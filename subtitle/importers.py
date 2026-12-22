"""Import timestamped subtitle files into the application's segment format."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

_TIMESTAMP = r"(?:\\d{2,}:)?\\d{2}:\\d{2}[.,]\\d{3}"
_TIMING_LINE = re.compile(
    rf"(?P<start>{_TIMESTAMP})\\s+-->\\s+(?P<end>{_TIMESTAMP})"
)


def _timestamp_to_seconds(value: str) -> float:
    token = value.strip().replace(",", ".")
    parts = token.split(":")
    if len(parts) == 3:
        hours_text, minutes_text, seconds_text = parts
        hours = int(hours_text)
    elif len(parts) == 2:
        hours = 0
        minutes_text, seconds_text = parts
    else:
        raise ValueError(f"Invalid subtitle timestamp: {value!r}")

    if "." not in seconds_text:
        raise ValueError(f"Timestamp milliseconds are missing: {value!r}")
    seconds_text, milliseconds_text = seconds_text.split(".", 1)
    minutes = int(minutes_text)
    seconds = int(seconds_text)
    milliseconds = int(milliseconds_text)

    if minutes > 59 or seconds > 59 or milliseconds > 999:
        raise ValueError(f"Subtitle timestamp is out of range: {value!r}")
    return hours * 3600 + minutes * 60 + seconds + milliseconds / 1000


def _parse_cue_blocks(payload: str, *, format_name: str) -> list[dict[str, Any]]:
    normalized = payload.replace("\r\n", "\n").replace("\r", "\n").lstrip("\ufeff")
    blocks = re.split(r"\n[ \t]*\n+", normalized.strip())
    segments: list[dict[str, Any]] = []

    for block_number, block in enumerate(blocks, start=1):
        lines = [line.rstrip() for line in block.split("\n")]
        if not any("-->" in line for line in lines):
            continue

        timing_index = next(i for i, line in enumerate(lines) if "-->" in line)
        timing = _TIMING_LINE.search(lines[timing_index])
        if timing is None:
            raise ValueError(
                f"{format_name} cue {block_number} has an invalid timing line."
            )

        try:
            start = _timestamp_to_seconds(timing.group("start"))
            end = _timestamp_to_seconds(timing.group("end"))
        except (ValueError, OverflowError) as exc:
            raise ValueError(
                f"{format_name} cue {block_number} has an invalid timestamp: {exc}"
            ) from exc

        if end <= start:
            raise ValueError(
                f"{format_name} cue {block_number} ends before or at its start."
            )

        cue_text = "\n".join(lines[timing_index + 1:]).strip()
        if not cue_text:
            raise ValueError(f"{format_name} cue {block_number} contains no text.")

        segments.append({"start": start, "end": end, "text": cue_text})

    if not segments:
        raise ValueError(f"No valid subtitle cues were found in the {format_name} file.")
    return segments


def load_srt(path: str | Path) -> list[dict[str, Any]]:
    """Read an SRT file as validated timestamped segment mappings."""
    source = Path(path).expanduser()
    if not source.is_file():
        raise FileNotFoundError(f"Subtitle file not found: {source}")
    try:
        payload = source.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError(
            "The subtitle file is not valid UTF-8. Re-save it as UTF-8 and retry."
        ) from exc
    return _parse_cue_blocks(payload, format_name="SRT")


def load_vtt(path: str | Path) -> list[dict[str, Any]]:
    """Read a WebVTT file as validated timestamped segment mappings."""
    source = Path(path).expanduser()
    if not source.is_file():
        raise FileNotFoundError(f"Subtitle file not found: {source}")
    try:
        payload = source.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError(
            "The subtitle file is not valid UTF-8. Re-save it as UTF-8 and retry."
        ) from exc

    normalized = payload.replace("\r\n", "\n").replace("\r", "\n")
    first_line = next((line.strip() for line in normalized.split("\n") if line.strip()), "")
    if not first_line.startswith("WEBVTT"):
        raise ValueError("The selected file does not contain a WEBVTT header.")

    # NOTE, STYLE, and REGION blocks are metadata, not subtitle cues.
    blocks = re.split(r"\n[ \t]*\n+", normalized.lstrip("\ufeff").strip())
    cue_blocks = [
        block for block in blocks
        if not block.lstrip().startswith(("WEBVTT", "NOTE", "STYLE", "REGION"))
    ]
    return _parse_cue_blocks("\n\n".join(cue_blocks), format_name="WebVTT")


def load_subtitle(path: str | Path) -> list[dict[str, Any]]:
    """Load an SRT or WebVTT file based on its extension."""
    source = Path(path).expanduser()
    suffix = source.suffix.lower()
    if suffix == ".srt":
        return load_srt(source)
    if suffix in {".vtt", ".webvtt"}:
        return load_vtt(source)
    raise ValueError("Supported external subtitle formats are .srt, .vtt, and .webvtt.")
