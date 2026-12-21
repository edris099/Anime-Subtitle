"""Timestamp alignment helpers for subtitle segments."""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from typing import Any

from core.models import Segment


def _finite_number(value: Any, name: str) -> float:
    if isinstance(value, bool):
        raise TypeError(f"{name} must be a finite number.")
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise TypeError(f"{name} must be a finite number.") from exc
    if not math.isfinite(number):
        raise ValueError(f"{name} must be finite.")
    return number


def _to_segment(value: Segment | Mapping[str, Any], index: int) -> Segment:
    if isinstance(value, Segment):
        return value
    if not isinstance(value, Mapping):
        raise TypeError(f"Segment {index} must be a Segment or mapping.")
    try:
        text = value["text"]
        if not isinstance(text, str):
            raise TypeError(f"Segment {index} text must be a string.")
        return Segment(
            start=_finite_number(value["start"], f"segment {index} start"),
            end=_finite_number(value["end"], f"segment {index} end"),
            text=text,
        )
    except KeyError as exc:
        raise ValueError(
            f"Segment {index} must contain start, end, and text."
        ) from exc


def align_segments(
    segments: Iterable[Segment | Mapping[str, Any]],
    *,
    offset: float = 0.0,
    clip_start: float | None = 0.0,
    clip_end: float | None = None,
) -> tuple[Segment, ...]:
    """Move local timestamps onto a shared timeline and optionally clip them.

    Args:
        segments: Timed segments, commonly produced from one audio chunk.
        offset: Number of seconds to add to every timestamp.
        clip_start: Optional lower boundary of the output timeline.
        clip_end: Optional exclusive upper boundary of the output timeline.

    Segments outside the clipping window are discarded. Partially intersecting
    segments are clipped to the window. Results are sorted chronologically.
    """
    shift = _finite_number(offset, "offset")
    lower = (
        None if clip_start is None
        else _finite_number(clip_start, "clip_start")
    )
    upper = (
        None if clip_end is None
        else _finite_number(clip_end, "clip_end")
    )

    if lower is not None and lower < 0:
        raise ValueError("clip_start cannot be negative.")
    if upper is not None and upper < 0:
        raise ValueError("clip_end cannot be negative.")
    if lower is not None and upper is not None and upper <= lower:
        raise ValueError("clip_end must be greater than clip_start.")

    aligned: list[Segment] = []
    for index, value in enumerate(segments, start=1):
        segment = _to_segment(value, index)
        start = segment.start + shift
        end = segment.end + shift

        if upper is not None and start >= upper:
            continue
        if lower is not None and end <= lower:
            continue

        if lower is not None:
            start = max(start, lower)
        if upper is not None:
            end = min(end, upper)

        if start < 0:
            raise ValueError(
                f"Aligned segment {index} starts before zero; "
                "provide a clip_start boundary."
            )
        if end <= start:
            continue

        aligned.append(Segment(start=start, end=end, text=segment.text))

    aligned.sort(key=lambda item: (item.start, item.end))
    return tuple(aligned)


def offset_segments(
    segments: Iterable[Segment | Mapping[str, Any]],
    offset: float,
) -> tuple[Segment, ...]:
    """Convenience wrapper that shifts timestamps onto a global timeline."""
    return align_segments(segments, offset=offset, clip_start=0.0)
