"""Plain UTF-8 transcript writer.

TXT exports contain transcript text only: no cue numbers, timestamps, or
chunk metadata. Segment order is retained as supplied by the caller so this
writer can export the original engine transcript independently of timed
subtitle formats.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from core.exceptions import SubtitleExportError


def _segment_text(segment: Any, index: int) -> str:
    if isinstance(segment, Mapping):
        text = segment.get("text")
    else:
        text = getattr(segment, "text", None)

    if not isinstance(text, str):
        raise SubtitleExportError(f"Segment {index} text is not a string.")

    cleaned = text.strip()
    if not cleaned:
        raise SubtitleExportError(f"Segment {index} text is empty.")
    return cleaned


def save_txt(segments: Iterable[Any], output_path: str | Path) -> Path:
    """Write one transcript segment per line, without timestamps or numbering."""
    lines = [_segment_text(segment, index) for index, segment in enumerate(segments, 1)]
    if not lines:
        raise SubtitleExportError("No transcript text to write.")

    destination = Path(output_path).expanduser().resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(destination.name + ".tmp")

    try:
        with temporary.open("w", encoding="utf-8", newline="\\n") as file:
            file.write("\\n".join(lines) + "\\n")
            file.flush()
        temporary.replace(destination)
    except OSError as exc:
        temporary.unlink(missing_ok=True)
        raise SubtitleExportError(f"Could not write TXT file: {exc}") from exc

    if not destination.is_file() or destination.stat().st_size == 0:
        raise SubtitleExportError("TXT export produced an empty file.")
    return destination
