"""Merge subtitle segment collections and remove overlap duplicates."""

from __future__ import annotations

import math
import unicodedata
from collections.abc import Iterable, Mapping
from difflib import SequenceMatcher
from typing import Any

from core.models import Segment, SubtitleDocument
from subtitle.alignment import align_segments


def _normalized_text(text: str) -> str:
    value = unicodedata.normalize("NFKC", text).casefold()
    return "".join(character for character in value if character.isalnum())


def _overlap_ratio(first: Segment, second: Segment) -> float:
    intersection = max(
        0.0,
        min(first.end, second.end) - max(first.start, second.start),
    )
    shorter = min(first.end - first.start, second.end - second.start)
    return intersection / shorter if shorter > 0 else 0.0


def _is_duplicate(
    first: Segment,
    second: Segment,
    *,
    time_tolerance: float,
    minimum_overlap: float,
    text_similarity: float,
) -> bool:
    same_timing = (
        abs(first.start - second.start) <= time_tolerance
        and abs(first.end - second.end) <= time_tolerance
    )
    temporal_match = (
        same_timing
        or _overlap_ratio(first, second) >= minimum_overlap
    )
    if not temporal_match:
        return False

    # Text similarity is comparatively expensive; calculate it only after
    # timestamps establish that these entries could be duplicates.
    first_text = _normalized_text(first.text)
    second_text = _normalized_text(second.text)
    if not first_text or not second_text:
        return False

    similarity = SequenceMatcher(
        None, first_text, second_text, autojunk=False
    ).ratio()
    return similarity >= text_similarity


def _preferred_text(first: str, second: str) -> str:
    """Prefer the transcript with more recoverable information."""
    first_key = (len(_normalized_text(first)), len(first.split()), len(first))
    second_key = (len(_normalized_text(second)), len(second.split()), len(second))
    return first if first_key >= second_key else second


def merge_segments(
    *groups: Iterable[Segment | Mapping[str, Any]],
    time_tolerance: float = 0.25,
    minimum_overlap: float = 0.60,
    text_similarity: float = 0.88,
) -> tuple[Segment, ...]:
    """Merge multiple segment collections in chronological order.

    Near-identical captions are treated as duplicates only when their timing
    is also close or their time intervals substantially overlap. When a
    duplicate is found, the longer/more informative text is retained and the
    timing range is widened to cover both entries.
    """
    tolerance = float(time_tolerance)
    overlap_threshold = float(minimum_overlap)
    similarity_threshold = float(text_similarity)

    if not math.isfinite(tolerance) or tolerance < 0:
        raise ValueError("time_tolerance must be finite and non-negative.")
    if not 0.0 <= overlap_threshold <= 1.0:
        raise ValueError("minimum_overlap must be between 0 and 1.")
    if not 0.0 <= similarity_threshold <= 1.0:
        raise ValueError("text_similarity must be between 0 and 1.")

    all_segments: list[Segment] = []
    for group in groups:
        all_segments.extend(align_segments(group))

    all_segments.sort(key=lambda item: (item.start, item.end))
    merged: list[Segment] = []

    for candidate in all_segments:
        duplicate_index: int | None = None
        for index in range(len(merged) - 1, -1, -1):
            existing = merged[index]
            if candidate.start - existing.end > tolerance:
                # Earlier entries may have much longer end times than the
                # immediately preceding segment, so do not stop the scan.
                continue
            if _is_duplicate(
                existing,
                candidate,
                time_tolerance=tolerance,
                minimum_overlap=overlap_threshold,
                text_similarity=similarity_threshold,
            ):
                duplicate_index = index
                break

        if duplicate_index is None:
            merged.append(candidate)
            continue

        existing = merged[duplicate_index]
        merged[duplicate_index] = Segment(
            start=min(existing.start, candidate.start),
            end=max(existing.end, candidate.end),
            text=_preferred_text(existing.text, candidate.text),
        )

    merged.sort(key=lambda item: (item.start, item.end))
    return tuple(merged)


def merge_documents(
    *documents: SubtitleDocument,
    time_tolerance: float = 0.25,
    minimum_overlap: float = 0.60,
    text_similarity: float = 0.88,
) -> SubtitleDocument:
    """Merge subtitle documents while preserving shared metadata when possible."""
    if not documents:
        raise ValueError("At least one subtitle document is required.")
    if any(not isinstance(document, SubtitleDocument) for document in documents):
        raise TypeError("All inputs must be SubtitleDocument instances.")

    segments = merge_segments(
        *(document.segments for document in documents),
        time_tolerance=time_tolerance,
        minimum_overlap=minimum_overlap,
        text_similarity=text_similarity,
    )
    if not segments:
        raise ValueError("Cannot create a subtitle document without segments.")

    languages = [item.language for item in documents if item.language]
    source_paths = [item.source_path for item in documents if item.source_path]
    engines = list(dict.fromkeys(
        item.engine for item in documents if item.engine
    ))

    return SubtitleDocument(
        segments=segments,
        language=languages[0] if languages and len(set(languages)) == 1 else None,
        source_path=source_paths[0] if source_paths and len(set(source_paths)) == 1 else None,
        engine=engines[0] if len(engines) == 1 else ("merged" if engines else None),
    )
