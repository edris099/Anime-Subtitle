"""Tests for subtitle formatting, alignment, and merge helpers."""

from __future__ import annotations

from pathlib import Path

import pytest

from core.exceptions import SubtitleExportError
from core.models import Segment, SubtitleDocument
from subtitle.alignment import align_segments, offset_segments
from subtitle.merger import merge_documents, merge_segments
from subtitle.srt import format_timestamp as srt_ts, save_srt
from subtitle.txt import save_txt
from subtitle.vtt import format_timestamp as vtt_ts, save_vtt


def test_srt_timestamp_format():
    assert srt_ts(0) == "00:00:00,000"
    assert srt_ts(1.5) == "00:00:01,500"
    assert srt_ts(3661.234) == "01:01:01,234"


def test_vtt_timestamp_format():
    assert vtt_ts(0) == "00:00:00.000"
    assert vtt_ts(1.5) == "00:00:01.500"
    assert vtt_ts(3661.234) == "01:01:01.234"


def test_save_srt_accepts_dicts_and_segments(tmp_path: Path):
    segments = [
        Segment(start=0.0, end=1.0, text="Hello"),
        {"start": 1.5, "end": 2.5, "text": "World"},
    ]
    output = save_srt(segments, tmp_path / "out.srt")
    content = output.read_text(encoding="utf-8")
    assert "1\n00:00:00,000 --> 00:00:01,000\nHello\n\n" in content
    assert "2\n00:00:01,500 --> 00:00:02,500\nWorld\n\n" in content


def test_save_srt_sorts_segments(tmp_path: Path):
    segments = [
        {"start": 5.0, "end": 6.0, "text": "Second"},
        {"start": 0.0, "end": 1.0, "text": "First"},
    ]
    output = save_srt(segments, tmp_path / "sorted.srt")
    content = output.read_text(encoding="utf-8")
    assert content.index("First") < content.index("Second")


def test_save_srt_rejects_empty_input(tmp_path: Path):
    with pytest.raises(SubtitleExportError):
        save_srt([], tmp_path / "empty.srt")


def test_save_srt_rejects_invalid_timestamps(tmp_path: Path):
    with pytest.raises(SubtitleExportError):
        save_srt([{"start": 2.0, "end": 1.0, "text": "bad"}], tmp_path / "bad.srt")


def test_save_vtt_replaces_arrow_in_text(tmp_path: Path):
    segments = [{"start": 0.0, "end": 1.0, "text": "a --> b"}]
    output = save_vtt(segments, tmp_path / "out.vtt")
    content = output.read_text(encoding="utf-8")
    assert content.startswith("WEBVTT")
    assert "a → b" in content
    assert "a --> b" not in content


def test_save_txt_writes_only_utf8_transcript_text(tmp_path: Path):
    output = save_txt(
        [
            {"start": 0.0, "end": 1.0, "text": "你好"},
            {"start": 1.5, "end": 2.5, "text": "سلام"},
        ],
        tmp_path / "transcript.txt",
    )
    content = output.read_text(encoding="utf-8")
    assert content == "你好\nسلام\n"
    assert "-->" not in content
    assert "00:00:" not in content
    assert not content.startswith("1\n")


def test_save_txt_rejects_empty_input(tmp_path: Path):
    with pytest.raises(SubtitleExportError):
        save_txt([], tmp_path / "empty.txt")


def test_align_segments_applies_chunk_offset_and_clips():
    result = align_segments(
        [{"start": 0.0, "end": 2.0, "text": "Hello"}],
        offset=8.0,
        clip_start=9.0,
        clip_end=10.0,
    )
    assert result == (Segment(start=9.0, end=10.0, text="Hello"),)


def test_offset_segments_shifts_to_global_time():
    result = offset_segments(
        [Segment(start=0.5, end=1.5, text="World")],
        4.0,
    )
    assert result[0].start == 4.5
    assert result[0].end == 5.5


def test_align_segments_discards_items_outside_clip_window():
    result = align_segments(
        [{"start": 0.0, "end": 1.0, "text": "Before"}],
        clip_start=3.0,
        clip_end=5.0,
    )
    assert result == ()


def test_merge_segments_removes_duplicate_overlap():
    first = [Segment(start=0.0, end=2.0, text="Hello world")]
    second = [Segment(start=0.2, end=2.1, text="Hello world!")]
    result = merge_segments(first, second)
    assert len(result) == 1
    assert result[0].start == 0.0
    assert result[0].end == 2.1


def test_merge_segments_keeps_repeated_caption_at_different_times():
    result = merge_segments(
        [Segment(start=0.0, end=1.0, text="Yes")],
        [Segment(start=4.0, end=5.0, text="Yes")],
    )
    assert len(result) == 2


def test_merge_documents_preserves_common_metadata():
    first = SubtitleDocument(
        segments=(Segment(0.0, 1.0, "Hello"),),
        language="en",
        source_path="video.mp4",
        engine="offline",
    )
    second = SubtitleDocument(
        segments=(Segment(0.2, 1.1, "Hello"),),
        language="en",
        source_path="video.mp4",
        engine="offline",
    )
    result = merge_documents(first, second)
    assert len(result.segments) == 1
    assert result.language == "en"
    assert result.source_path == "video.mp4"
    assert result.engine == "offline"


def test_merge_segments_checks_long_overlaps_behind_shorter_entries():
    long_caption = Segment(start=0.0, end=20.0, text="A long sentence")
    intervening = Segment(start=1.0, end=2.0, text="Unrelated short text")
    duplicate = Segment(start=10.0, end=12.0, text="A long sentence")

    result = merge_segments(
        [long_caption],
        [intervening],
        [duplicate],
    )

    assert len(result) == 2
    assert result[0].start == 0.0
    assert result[0].end == 20.0
    assert result[1].text == "Unrelated short text"



def test_load_srt_supports_bom_crlf_cue_ids_and_multiline_text(tmp_path):
    from subtitle.importers import load_srt

    path = tmp_path / "captions.srt"
    path.write_text(
        "\\ufeff1\\r\\n00:00:01,250 --> 00:00:02,500\\r\\n第一行\\r\\n第二行\\r\\n\\r\\n"
        "2\\r\\n00:00:03,000 --> 00:00:04,000\\r\\nسلام\\r\\n",
        encoding="utf-8",
    )

    result = load_srt(path)
    assert result == [
        {"start": 1.25, "end": 2.5, "text": "第一行\\n第二行"},
        {"start": 3.0, "end": 4.0, "text": "سلام"},
    ]


def test_load_vtt_supports_short_timestamps_and_cue_settings(tmp_path):
    from subtitle.importers import load_vtt

    path = tmp_path / "captions.vtt"
    path.write_text(
        "WEBVTT\\n\\n"
        "intro\\n00:01.500 --> 00:03.000 align:start position:10%\\nHello\\n\\n"
        "00:00:05.000 --> 00:00:06.250\\n你好\\n",
        encoding="utf-8",
    )

    result = load_vtt(path)
    assert result == [
        {"start": 1.5, "end": 3.0, "text": "Hello"},
        {"start": 5.0, "end": 6.25, "text": "你好"},
    ]


def test_load_subtitle_rejects_unknown_extensions(tmp_path):
    from subtitle.importers import load_subtitle

    path = tmp_path / "captions.ass"
    path.write_text("[Script Info]", encoding="utf-8")
    with pytest.raises(ValueError, match="Supported external"):
        load_subtitle(path)


def test_load_srt_rejects_invalid_timing(tmp_path):
    from subtitle.importers import load_srt

    path = tmp_path / "bad.srt"
    path.write_text("1\\n00:00:02,000 --> 00:00:01,000\\nwrong\\n", encoding="utf-8")
    with pytest.raises(ValueError, match="ends before"):
        load_srt(path)
