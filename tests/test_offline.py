"""Tests for offline-engine text normalization and diagnostics."""

from __future__ import annotations

from types import SimpleNamespace

from engines.offline import OfflineEngine


def test_normalize_text_maps_arabic_yeh_and_kaf_for_persian():
    assert OfflineEngine.normalize_text("ي ك") == "ی ک"


def test_text_flags_detect_long_repeated_word_runs():
    flags = OfflineEngine._text_flags("echo echo echo echo echo")
    assert "long_repeated_word_run" in flags


def test_make_record_keeps_valid_transcript_text():
    raw = SimpleNamespace(
        start=0.25,
        end=1.5,
        text="A valid spoken sentence.",
        avg_logprob=-0.2,
        no_speech_prob=0.1,
        compression_ratio=1.2,
        temperature=0.0,
        seek=0,
    )
    record = OfflineEngine._make_record(raw, 3)
    assert record is not None
    assert record["start"] == 0.25
    assert record["end"] == 1.5
    assert record["text"] == "A valid spoken sentence."
    assert record["segment_index"] == 3
    assert record["needs_review"] is False


def test_make_record_rejects_non_finite_timestamp():
    raw = SimpleNamespace(start=float("nan"), end=1.5, text="Invalid")
    assert OfflineEngine._make_record(raw, 0) is None
