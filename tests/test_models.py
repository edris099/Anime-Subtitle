"""Validation tests for shared data models."""

from __future__ import annotations

import math

import pytest

from core.models import Segment, TranscriptionResult


@pytest.mark.parametrize("value", [math.nan, math.inf, -math.inf, -0.01, 1.01])
def test_transcription_result_rejects_invalid_language_probability(value):
    with pytest.raises(ValueError, match="language probability"):
        TranscriptionResult(
            language="en",
            segments=(Segment(start=0.0, end=1.0, text="hello"),),
            language_probability=value,
        )


@pytest.mark.parametrize("value", [0.0, 0.5, 1.0, None])
def test_transcription_result_accepts_valid_language_probability(value):
    result = TranscriptionResult(
        language="en",
        segments=(Segment(start=0.0, end=1.0, text="hello"),),
        language_probability=value,
    )
    assert result.language_probability == value
