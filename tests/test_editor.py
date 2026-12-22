"""Tests for safe cue text editing and translation replacement."""

from __future__ import annotations

import pytest

from subtitle.editor import apply_segment_text_edits, apply_segment_texts


def test_apply_segment_text_edits_preserves_timing_order_and_metadata():
    source = [
        {"start": 2.0, "end": 3.5, "text": "Hello", "review_level": "low"},
        {"start": 4.0, "end": 5.0, "text": "World"},
    ]

    result = apply_segment_text_edits(source, {0: "سلام", 1: "دنیا"})

    assert result == [
        {"start": 2.0, "end": 3.5, "text": "سلام", "review_level": "low"},
        {"start": 4.0, "end": 5.0, "text": "دنیا"},
    ]
    assert source[0]["text"] == "Hello"


def test_apply_segment_text_edits_rejects_empty_text_and_bad_indexes():
    source = [{"start": 0.0, "end": 1.0, "text": "Hello"}]

    with pytest.raises(ValueError, match="cannot be empty"):
        apply_segment_text_edits(source, {0: "  "})
    with pytest.raises(IndexError, match="outside"):
        apply_segment_text_edits(source, {1: "Extra"})
    with pytest.raises(TypeError, match="integers"):
        apply_segment_text_edits(source, {"0": "wrong"})


def test_apply_segment_texts_requires_one_text_per_cue():
    source = [
        {"start": 0.0, "end": 1.0, "text": "One"},
        {"start": 1.0, "end": 2.0, "text": "Two"},
    ]

    result = apply_segment_texts(source, ["یک", "دو"])
    assert [segment["text"] for segment in result] == ["یک", "دو"]
    assert [(segment["start"], segment["end"]) for segment in result] == [
        (0.0, 1.0), (1.0, 2.0)
    ]

    with pytest.raises(ValueError, match="Expected 2"):
        apply_segment_texts(source, ["only one"])


def test_apply_segment_text_edits_accepts_segment_objects():
    from core.models import Segment

    result = apply_segment_text_edits(
        [Segment(start=0.0, end=1.0, text="Hello")],
        {0: "سلام"},
    )
    assert result == [{"start": 0.0, "end": 1.0, "text": "سلام"}]


def test_apply_segment_text_edits_rejects_invalid_timestamp_ranges():
    with pytest.raises(ValueError, match="invalid time range"):
        apply_segment_text_edits(
            [{"start": 1.0, "end": 1.0, "text": "bad"}],
            {0: "good"},
        )



def test_apply_translation_text_maps_crlf_lines_without_shifting_cues():
    from subtitle.editor import apply_translation_text

    source = [
        {"start": 0.0, "end": 1.0, "text": "Hello"},
        {"start": 2.0, "end": 3.0, "text": "World"},
    ]
    result = apply_translation_text(source, "سلام\r\nدنیا\r\n")

    assert [item["text"] for item in result] == ["سلام", "دنیا"]
    assert [(item["start"], item["end"]) for item in result] == [
        (0.0, 1.0), (2.0, 3.0)
    ]


def test_apply_translation_text_rejects_internal_blank_line():
    from subtitle.editor import apply_translation_text

    source = [
        {"start": 0.0, "end": 1.0, "text": "One"},
        {"start": 2.0, "end": 3.0, "text": "Two"},
        {"start": 4.0, "end": 5.0, "text": "Three"},
    ]
    with pytest.raises(ValueError, match="cannot be empty"):
        apply_translation_text(source, "یک\n\nسه")


def test_apply_translation_text_rejects_cue_count_mismatch():
    from subtitle.editor import apply_translation_text

    source = [{"start": 0.0, "end": 1.0, "text": "Hello"}]
    with pytest.raises(ValueError, match="Expected 1"):
        apply_translation_text(source, "سلام\nدنیا")
