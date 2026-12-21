"""SRT (SubRip) writer.

Accepts any segment mapping with ``start``, ``end`` and ``text`` keys, so it
works directly with engine output dicts as well as ``core.models.Segment``.
Timestamps are clamped to a sane range and ordered chronologically before
writing so hand-edited or merged subtitle lists cannot produce malformed SRT.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Iterable

from core.exceptions import SubtitleExportError


def format_timestamp(seconds: float) -> str:
    """Format seconds as ``HH:MM:SS,mmm`` (SRT timestamp)."""
    if isinstance(seconds, bool) or not isinstance(seconds, (int, float)):
        raise TypeError("seconds must be a number")
    if not math.isfinite(seconds):
        raise ValueError("seconds must be finite")
    if seconds < 0:
        seconds = 0.0

    milliseconds = int(round(seconds * 1000))
    hours, milliseconds = divmod(milliseconds, 3_600_000)
    minutes, milliseconds = divmod(milliseconds, 60_000)
    secs, milliseconds = divmod(milliseconds, 1000)

    return f"{hours:02}:{minutes:02}:{secs:02},{milliseconds:03}"


def _coerce_segment(segment: Any, index: int) -> tuple[float, float, str]:
    """Validate one segment and return ``(start, end, text)``."""
    if isinstance(segment, dict):
        try:
            start = float(segment["start"])
            end = float(segment["end"])
            text = segment["text"]
        except (KeyError, TypeError, ValueError) as exc:
            raise SubtitleExportError(
                f"Segment {index} is missing start/end/text."
            ) from exc
    else:
        try:
            start = float(getattr(segment, "start"))
            end = float(getattr(segment, "end"))
            text = getattr(segment, "text")
        except (AttributeError, TypeError, ValueError) as exc:
            raise SubtitleExportError(
                f"Segment {index} is missing start/end/text."
            ) from exc

    if isinstance(segment, dict):
        raw_start = segment.get("start")
        raw_end = segment.get("end")
    else:
        raw_start = getattr(segment, "start", None)
        raw_end = getattr(segment, "end", None)

    if isinstance(raw_start, bool) or isinstance(raw_end, bool):
        raise SubtitleExportError(f"Segment {index} has boolean timestamps.")

    if not math.isfinite(start) or not math.isfinite(end):
        raise SubtitleExportError(f"Segment {index} has non-finite timestamps.")
    if start < 0:
        raise SubtitleExportError(f"Segment {index} has a negative start time.")
    if end <= start:
        raise SubtitleExportError(
            f"Segment {index} has end <= start ({start:.3f} → {end:.3f})."
        )

    if not isinstance(text, str):
        raise SubtitleExportError(f"Segment {index} text is not a string.")
    cleaned = " ".join(text.split()).strip()
    if not cleaned:
        raise SubtitleExportError(f"Segment {index} text is empty.")

    return start, end, cleaned


def _normalize_segments(segments: Iterable[Any]) -> list[tuple[float, float, str]]:
    """Validate, clean, and chronologically sort segments."""
    normalized: list[tuple[float, float, str]] = []
    for index, segment in enumerate(segments, start=1):
        normalized.append(_coerce_segment(segment, index))

    if not normalized:
        raise SubtitleExportError("No subtitle segments to write.")

    normalized.sort(key=lambda item: (item[0], item[1]))
    return normalized


def save_srt(segments: Iterable[Any], output_path: str | Path) -> Path:
    """Write segments to an SRT file and return the resolved path.

    The destination is created atomically: content is written to a temporary
    file in the same directory and moved into place only after a successful
    flush, so a crashed write never leaves a truncated SRT behind.
    """
    destination = Path(output_path).expanduser().resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)

    entries = _normalize_segments(segments)

    lines: list[str] = []
    for index, (start, end, text) in enumerate(entries, start=1):
        lines.append(str(index))
        lines.append(f"{format_timestamp(start)} --> {format_timestamp(end)}")
        lines.append(text)
        lines.append("")

    # A trailing empty line separates the final cue from any later appended data.
    payload = "\n".join(lines) + "\n"

    temp_path = destination.with_name(destination.name + ".tmp")
    try:
        with temp_path.open("w", encoding="utf-8", newline="\n") as file:
            file.write(payload)
            file.flush()
        temp_path.replace(destination)
    except OSError as exc:
        temp_path.unlink(missing_ok=True)
        raise SubtitleExportError(
            f"Could not write SRT file: {exc}"
        ) from exc

    if not destination.exists() or destination.stat().st_size == 0:
        raise SubtitleExportError("SRT export produced an empty file.")

    return destination