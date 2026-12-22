"""Safe cue-text editing helpers; timing and cue order are preserved."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any


def _copy_segment(segment: Any, index: int) -> dict[str, Any]:
    if isinstance(segment, Mapping):
        item = dict(segment)
    else:
        item = {
            "start": getattr(segment, "start", None),
            "end": getattr(segment, "end", None),
            "text": getattr(segment, "text", None),
        }

    try:
        start = float(item["start"])
        end = float(item["end"])
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"Segment {index + 1} has invalid timestamps.") from exc

    if not math.isfinite(start) or not math.isfinite(end) or start < 0 or end <= start:
        raise ValueError(f"Segment {index + 1} has an invalid time range.")
    if not isinstance(item.get("text"), str):
        raise ValueError(f"Segment {index + 1} text must be a string.")

    item["start"] = start
    item["end"] = end
    return item


def apply_segment_text_edits(
    segments: Sequence[Any],
    edits: Mapping[int, str],
) -> list[dict[str, Any]]:
    """Apply zero-based cue edits without changing timing or segment order."""
    if not isinstance(edits, Mapping):
        raise TypeError("Cue edits must be a mapping of zero-based indexes to text.")

    result = [_copy_segment(segment, index) for index, segment in enumerate(segments)]
    for index, text in edits.items():
        if isinstance(index, bool) or not isinstance(index, int):
            raise TypeError("Cue edit indexes must be integers.")
        if index < 0 or index >= len(result):
            raise IndexError(f"Cue index {index} is outside the segment list.")
        if not isinstance(text, str):
            raise TypeError(f"Edited text for cue {index + 1} must be a string.")
        if not text.strip():
            raise ValueError(f"Cue {index + 1} cannot be empty.")
        result[index]["text"] = text.strip()

    return result


def apply_segment_texts(
    segments: Sequence[Any],
    texts: Sequence[str],
) -> list[dict[str, Any]]:
    """Replace all cue texts (e.g. pasted translations) while retaining timing."""
    if isinstance(texts, (str, bytes)) or not isinstance(texts, Sequence):
        raise TypeError("Cue texts must be a sequence of strings.")
    if len(segments) != len(texts):
        raise ValueError(
            f"Expected {len(segments)} cue texts, received {len(texts)}."
        )
    return apply_segment_text_edits(
        segments,
        {index: text for index, text in enumerate(texts)},
    )



def apply_translation_text(
    segments: Sequence[Any],
    payload: str,
) -> list[dict[str, Any]]:
    """Map UTF-8 plain text to cues, requiring exactly one physical line per cue.

    CRLF, LF, and CR are normalized. One final line terminator is ignored,
    while internal empty lines are preserved and rejected by cue validation.
    """
    if not isinstance(payload, str):
        raise TypeError("Translation content must be text.")
    normalized = payload.replace("\r\n", "\n").replace("\r", "\n")
    texts = normalized.split("\n")
    if normalized.endswith("\n"):
        texts.pop()
    return apply_segment_texts(segments, texts)
