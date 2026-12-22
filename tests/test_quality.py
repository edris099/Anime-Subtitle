"""Tests for subtitle quality scoring and non-destructive duplicate suggestions."""

from __future__ import annotations

import pytest

from core.models import Segment
from subtitle.quality import analyze_subtitles, find_duplicate_candidates


def test_clean_subtitles_receive_full_heuristic_score():
    report = analyze_subtitles([
        {"start": 0.0, "end": 1.4, "text": "Hello there."},
        {"start": 2.0, "end": 3.2, "text": "How are you?"},
    ])

    assert report["score"] == 100
    assert report["rating"] == "strong"
    assert report["issue_count"] == 0
    assert report["confidence_metrics_available"] is False
    assert any("does not measure semantic accuracy" in note for note in report["notes"])


def test_asr_review_signals_and_text_issues_reduce_the_score():
    report = analyze_subtitles([
        {
            "start": 0.0,
            "end": 0.08,
            "text": "echo echo echo echo echo",
            "avg_logprob": -1.5,
            "no_speech_prob": 0.9,
            "review_level": "high",
        }
    ])

    codes = {issue["code"] for issue in report["issues"]}
    assert report["score"] < 100
    assert report["confidence_metrics_available"] is True
    assert report["confidence_checked_segments"] == 1
    assert "extremely_short_duration" in codes
    assert "repeated_word_run" in codes
    assert "low_asr_log_probability" in codes
    assert "high_no_speech_probability" in codes


def test_duplicate_candidates_only_cover_nearby_similar_cues_and_do_not_mutate():
    cues = [
        {"start": 1.0, "end": 2.5, "text": "Hello, world!"},
        {"start": 1.1, "end": 2.6, "text": "Hello world"},
        {"start": 20.0, "end": 21.0, "text": "Hello world"},
    ]
    original = [dict(cue) for cue in cues]

    candidates = find_duplicate_candidates(cues)
    report = analyze_subtitles(cues)

    assert len(candidates) == 1
    assert candidates[0]["first_index"] == 1
    assert candidates[0]["second_index"] == 2
    assert candidates[0]["exact_text_match"] is True
    assert report["duplicate_candidate_count"] == 1
    assert "possible_duplicate" in {issue["code"] for issue in report["issues"]}
    assert cues == original


def test_duplicate_detector_accepts_segment_dataclasses():
    candidates = find_duplicate_candidates([
        Segment(0.0, 1.5, "سلام دنیا"),
        Segment(0.1, 1.6, "سلام، دنیا"),
    ])
    assert len(candidates) == 1
    assert candidates[0]["similarity"] == 1.0


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"time_tolerance": -1}, "time_tolerance"),
        ({"minimum_overlap": 1.1}, "minimum_overlap"),
        ({"text_similarity": float("nan")}, "text_similarity"),
    ],
)
def test_duplicate_detector_rejects_invalid_thresholds(kwargs, message):
    with pytest.raises(ValueError, match=message):
        find_duplicate_candidates([], **kwargs)


def test_long_and_fast_cues_are_flagged_without_confidence_data():
    report = analyze_subtitles([
        {
            "start": 0.0,
            "end": 13.0,
            "text": "This is a fairly long subtitle that might be difficult to read quickly.",
        }
    ])
    codes = {issue["code"] for issue in report["issues"]}
    assert "long_duration" in codes
    assert "high_reading_speed" in codes
    assert report["confidence_metrics_available"] is False
