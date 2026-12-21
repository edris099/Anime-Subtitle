"""Immutable data models shared across engines, subtitle writers, and GUI."""

from __future__ import annotations

from dataclasses import dataclass
from math import isfinite


@dataclass(frozen=True, slots=True)
class Segment:
    """One timed subtitle entry."""

    start: float
    end: float
    text: str

    def __post_init__(self) -> None:
        if not isfinite(self.start) or not isfinite(self.end):
            raise ValueError("Timestamps must be finite")
        if not 0 <= self.start < self.end:
            raise ValueError("Invalid segment timestamps")
        if not self.text.strip():
            raise ValueError("Segment text cannot be empty")


@dataclass(frozen=True, slots=True)
class TranscriptionResult:
    """Result of a transcription run at the engine level."""

    language: str
    segments: tuple[Segment, ...]
    language_probability: float | None = None

    def __post_init__(self) -> None:
        if not self.language.strip():
            raise ValueError("Language cannot be empty")
        if self.language_probability is not None:
            if (
                not isfinite(self.language_probability)
                or not 0 <= self.language_probability <= 1
            ):
                raise ValueError("Invalid language probability")


@dataclass(frozen=True, slots=True)
class SubtitleDocument:
    """A finalized subtitle file ready to be written to disk."""

    segments: tuple[Segment, ...]
    language: str | None = None
    source_path: str | None = None
    engine: str | None = None

    def __post_init__(self) -> None:
        if not self.segments:
            raise ValueError("Subtitle document must contain at least one segment")