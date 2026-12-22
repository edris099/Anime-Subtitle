"""Media inspection helpers built on FFprobe."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from utils.audio import FFPROBE_TIMEOUT_SECONDS, _require_binary, _run_cancellable


def _parse_rate(value: object) -> float | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        if "/" in value:
            numerator, denominator = value.split("/", 1)
            divisor = float(denominator)
            result = float(numerator) / divisor if divisor else None
        else:
            result = float(value)
    except (ValueError, ZeroDivisionError, OverflowError):
        return None
    return result if result is not None and math.isfinite(result) and result > 0 else None


def _optional_int(value: object) -> int | None:
    try:
        parsed = int(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return parsed if parsed >= 0 else None


def probe_media(media_path: str | Path) -> dict[str, Any]:
    """Return media duration, container name, video details, and audio tracks.

    Audio index values are FFprobe's global stream indexes. Pass one of these
    values to extract_audio(audio_stream_index=...) to select the exact stream.
    """
    path = Path(media_path).expanduser().resolve()
    if not path.exists():
        raise FileNotFoundError(f"Media file not found: {path}")
    if not path.is_file():
        raise ValueError(f"Selected media path is not a file: {path}")
    if path.stat().st_size == 0:
        raise ValueError(f"Media file is empty: {path}")

    ffprobe = _require_binary("ffprobe")
    command = [
        ffprobe,
        "-v", "error",
        "-show_format",
        "-show_streams",
        "-of", "json",
        str(path),
    ]
    returncode, stdout, stderr = _run_cancellable(
        command,
        label="FFprobe",
        timeout=FFPROBE_TIMEOUT_SECONDS,
    )
    if returncode != 0:
        raise RuntimeError(
            f"FFprobe could not inspect {path.name}: "
            f"{stderr.strip() or 'no diagnostic output'}"
        )

    try:
        payload = json.loads(stdout)
    except (json.JSONDecodeError, TypeError) as exc:
        raise RuntimeError("FFprobe returned invalid JSON media metadata.") from exc
    if not isinstance(payload, dict):
        raise RuntimeError("FFprobe returned an invalid media metadata object.")

    raw_format = payload.get("format")
    raw_format = raw_format if isinstance(raw_format, dict) else {}
    raw_streams = payload.get("streams")
    raw_streams = raw_streams if isinstance(raw_streams, list) else []

    duration = None
    try:
        candidate = float(raw_format.get("duration"))
        if math.isfinite(candidate) and candidate > 0:
            duration = candidate
    except (TypeError, ValueError, OverflowError):
        pass

    video_streams: list[dict[str, Any]] = []
    audio_streams: list[dict[str, Any]] = []

    for stream in raw_streams:
        if not isinstance(stream, dict):
            continue
        index = _optional_int(stream.get("index"))
        tags = stream.get("tags")
        tags = tags if isinstance(tags, dict) else {}
        codec = str(stream.get("codec_name") or "unknown")

        if stream.get("codec_type") == "video":
            video_streams.append({
                "index": index,
                "codec": codec,
                "width": _optional_int(stream.get("width")),
                "height": _optional_int(stream.get("height")),
                "frame_rate": _parse_rate(
                    stream.get("avg_frame_rate") or stream.get("r_frame_rate")
                ),
            })
        elif stream.get("codec_type") == "audio":
            audio_streams.append({
                "index": index,
                "codec": codec,
                "language": str(tags.get("language") or ""),
                "title": str(tags.get("title") or ""),
                "sample_rate": _optional_int(stream.get("sample_rate")),
                "channels": _optional_int(stream.get("channels")),
                "channel_layout": str(stream.get("channel_layout") or ""),
            })

    return {
        "path": str(path),
        "size_bytes": path.stat().st_size,
        "duration": duration,
        "format_name": str(raw_format.get("format_name") or "unknown"),
        "video_streams": video_streams,
        "audio_streams": audio_streams,
    }
