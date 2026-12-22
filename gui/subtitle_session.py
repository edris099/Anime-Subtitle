"""Build the common in-memory session used by imported subtitle files."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from subtitle.importers import load_subtitle


def build_subtitle_session(
    subtitle_path: str | Path,
    *,
    engine: str,
    source_type: str,
    language: str | None = None,
) -> dict[str, Any]:
    """Load a validated SRT/VTT file into the structure expected by the GUI editor."""
    path = Path(subtitle_path).expanduser().resolve()
    segments = load_subtitle(path)
    snapshots = [dict(segment) for segment in segments]
    return {
        "engine": engine,
        "language": language,
        "segments": segments,
        "raw_segments": [dict(segment) for segment in snapshots],
        "output_path": str(path),
        "output_paths": {},
        "source_path": str(path),
        "source_type": source_type,
        "source_segments": [dict(segment) for segment in snapshots],
    }
