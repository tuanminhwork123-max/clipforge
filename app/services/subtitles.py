from __future__ import annotations

from pathlib import Path
import textwrap

from app.schemas import SubtitleCue

_MAX_LINE_CHARS = 34

_ASS_HEADER_TEMPLATE = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Arial,62,&H0000FFFF,&H00FFFFFF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,4,2,2,60,60,{margin_v},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"""


def _format_ass_timestamp(seconds: float) -> str:
    total_cs = max(0, round(float(seconds) * 100))
    cs = total_cs % 100
    total_s = total_cs // 100
    s = total_s % 60
    total_m = total_s // 60
    m = total_m % 60
    h = total_m // 60
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _escape_ass_literal(text: str) -> str:
    return text.replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}")


def _wrap_plain_text(text: str, max_chars: int = _MAX_LINE_CHARS) -> str:
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    wrapped_lines: list[str] = []
    for paragraph in normalized.split("\n"):
        if not paragraph.strip():
            continue
        lines = textwrap.wrap(
            paragraph.strip(),
            width=max_chars,
            break_long_words=True,
            break_on_hyphens=False,
        )
        wrapped_lines.extend(_escape_ass_literal(line) for line in lines)
    return r"\N".join(wrapped_lines)


def _format_cue_dialogue_text(cue: SubtitleCue, max_chars: int = _MAX_LINE_CHARS) -> str:
    clean_words = [w for w in cue.words if w.word.strip()]
    words_joined = " ".join(w.word.strip() for w in clean_words)
    text_normalized = " ".join(cue.text.split())

    # Fall back to plain text if words are missing or user edited cue.text manually.
    if not clean_words or words_joined != text_normalized:
        return _wrap_plain_text(cue.text, max_chars=max_chars)

    parts: list[str] = []
    cursor = cue.start_sec
    line_len = 0

    for w in clean_words:
        word_text = w.word.strip()
        w_start = max(cursor, w.start_sec)
        gap_cs = round((w_start - cursor) * 100)
        dur_cs = max(1, round((max(w_start, w.end_sec) - w_start) * 100))
        cursor = max(w_start, w.end_sec)

        if line_len > 0 and line_len + 1 + len(word_text) > max_chars:
            sep = r"\N"
            line_len = len(word_text)
        elif line_len > 0:
            sep = " "
            line_len += 1 + len(word_text)
        else:
            sep = ""
            line_len = len(word_text)

        gap_tag = f"{{\\k{gap_cs}}}" if gap_cs > 0 else ""
        parts.append(f"{sep}{gap_tag}{{\\k{dur_cs}}}{_escape_ass_literal(word_text)}")

    return "".join(parts)


def build_ass_subtitles(
    cues: list[SubtitleCue],
    output_ass_path: Path,
    margin_v: int = 240,
) -> Path:
    """Compile SubtitleCue entries into a 1080x1920 UTF-8 BOM ASS subtitle file."""
    out_path = Path(output_ass_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    lines = [_ASS_HEADER_TEMPLATE.format(margin_v=int(margin_v))]
    for cue in cues:
        if not cue.text.strip():
            continue
        start = _format_ass_timestamp(cue.start_sec)
        end = _format_ass_timestamp(max(cue.start_sec + 0.01, cue.end_sec))
        dialogue_text = _format_cue_dialogue_text(cue)
        if dialogue_text:
            lines.append(f"Dialogue: 0,{start},{end},Default,,0,0,0,,{dialogue_text}")

    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8-sig")
    return out_path
