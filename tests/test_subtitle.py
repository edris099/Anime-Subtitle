"""Tests for the SRT and VTT writers."""

from __future__ import annotations

from pathlib import Path

import pytest

from core.exceptions import SubtitleExportError
from core.models import Segment
from subtitle.srt import format_timestamp as srt_ts, save_srt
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