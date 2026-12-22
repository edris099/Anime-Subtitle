"""Media inspection and embedded subtitle extraction helpers powered by FFmpeg."""

from __future__ import annotations

import importlib.util
import json
import math
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable

from config import OUTPUT_DIR
from core.exceptions import OperationCancelledError
from utils.audio import (
    FFPROBE_TIMEOUT_SECONDS,
    FFMPEG_TIMEOUT_SECONDS,
    _is_cancelled,
    _require_binary,
    _run_cancellable,
)

# Text-based streams can be exported as editable subtitle files. Bitmap
# subtitles (PGS/VobSub/DVB) are reported but require OCR for text conversion.
_TEXT_SUBTITLE_CODECS = {
    "subrip": ("srt", "copy"),
    "ass": ("ass", "copy"),
    "ssa": ("ass", "copy"),
    "webvtt": ("vtt", "copy"),
    "mov_text": ("srt", "srt"),
    "text": ("srt", "srt"),
}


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
    subtitle_streams: list[dict[str, Any]] = []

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
        elif stream.get("codec_type") == "subtitle":
            export_info = _TEXT_SUBTITLE_CODECS.get(codec)
            subtitle_streams.append({
                "index": index,
                "codec": codec,
                "language": str(tags.get("language") or ""),
                "title": str(tags.get("title") or ""),
                "extractable": export_info is not None,
                "ocr_supported": codec == "hdmv_pgs_subtitle",
                "output_format": export_info[0] if export_info else None,
            })

    return {
        "path": str(path),
        "size_bytes": path.stat().st_size,
        "duration": duration,
        "format_name": str(raw_format.get("format_name") or "unknown"),
        "video_streams": video_streams,
        "audio_streams": audio_streams,
        "subtitle_streams": subtitle_streams,
    }



def extract_subtitle_track(
    media_path: str | Path,
    subtitle_stream_index: int,
    output_dir: str | Path | None = None,
) -> Path:
    """Extract one embedded text subtitle stream without modifying the source.

    Text codecs are copied when possible. MOV_TEXT is converted to SubRip.
    Image-based subtitle codecs are not converted to text and raise a clear
    error instead of producing a misleading or empty file.
    """
    if isinstance(subtitle_stream_index, bool) or not isinstance(subtitle_stream_index, int):
        raise TypeError("subtitle_stream_index must be an integer.")
    if subtitle_stream_index < 0:
        raise ValueError("subtitle_stream_index cannot be negative.")

    path = Path(media_path).expanduser().resolve()
    info = probe_media(path)
    stream = next(
        (
            item for item in info["subtitle_streams"]
            if item["index"] == subtitle_stream_index
        ),
        None,
    )
    if stream is None:
        raise ValueError(
            f"Subtitle stream {subtitle_stream_index} was not found in {path.name}."
        )

    codec = stream["codec"]
    export_info = _TEXT_SUBTITLE_CODECS.get(codec)
    if export_info is None:
        raise ValueError(
            f"Subtitle stream {subtitle_stream_index} uses image codec '{codec}'. "
            "It cannot be exported as editable text without OCR."
        )

    extension, subtitle_codec = export_info
    directory = Path(output_dir) if output_dir is not None else OUTPUT_DIR
    directory = directory.expanduser().resolve()
    directory.mkdir(parents=True, exist_ok=True)

    base = f"{path.stem}_subtitle_stream{subtitle_stream_index}"
    destination = directory / f"{base}.{extension}"
    suffix = 2
    while destination.exists():
        destination = directory / f"{base}_{suffix}.{extension}"
        suffix += 1

    fd, temporary_name = tempfile.mkstemp(
        prefix=".animesubtitle_subtitle_",
        suffix=f".{extension}",
        dir=directory,
    )
    os.close(fd)
    temporary = Path(temporary_name)

    command = [
        _require_binary("ffmpeg"),
        "-nostdin",
        "-hide_banner",
        "-loglevel", "error",
        "-y",
        "-i", str(path),
        "-map", f"0:{subtitle_stream_index}",
        "-c:s", subtitle_codec,
        str(temporary),
    ]

    try:
        returncode, _, stderr = _run_cancellable(
            command,
            label="FFmpeg (subtitle extraction)",
            timeout=FFMPEG_TIMEOUT_SECONDS,
            cleanup=lambda: temporary.unlink(missing_ok=True),
        )
        if returncode != 0:
            raise RuntimeError(
                f"FFmpeg could not extract subtitle stream {subtitle_stream_index}: "
                f"{stderr.strip() or 'no diagnostic output'}"
            )
        if not temporary.is_file() or temporary.stat().st_size == 0:
            raise RuntimeError("FFmpeg produced an empty subtitle file.")

        try:
            os.link(temporary, destination)
        except FileExistsError:
            raise FileExistsError(
                f"Subtitle output already exists: {destination}"
            ) from None
        return destination
    finally:
        temporary.unlink(missing_ok=True)



def extract_pgs_subtitle_track(
    media_path: str | Path,
    subtitle_stream_index: int,
    ocr_language: str,
    output_dir: str | Path | None = None,
    should_cancel: Callable[[], bool] | None = None,
    project_path: str | Path | None = None,
) -> Path:
    """Convert one embedded PGS image track to editable SRT using pgsrip OCR.

    The SUP and OCR intermediates are retained in the active project's temp/
    folder when project_path is supplied, so cancellation and failures remain
    inspectable and can be removed through explicit project cleanup.
    """
    if isinstance(subtitle_stream_index, bool) or not isinstance(subtitle_stream_index, int):
        raise TypeError("subtitle_stream_index must be an integer.")
    if subtitle_stream_index < 0:
        raise ValueError("subtitle_stream_index cannot be negative.")

    if not isinstance(ocr_language, str):
        raise TypeError("ocr_language must be a language code string.")
    language = ocr_language.strip().replace("_", "-")
    if not re.fullmatch(r"[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8})*", language):
        raise ValueError("Enter a valid OCR language code, such as eng, jpn, zh, or fas.")
    if language.lower() == "und":
        raise ValueError("The OCR language is unknown. Enter a language code such as eng or jpn.")

    if _is_cancelled(should_cancel):
        raise OperationCancelledError("PGS OCR cancelled by user.")

    path = Path(media_path).expanduser().resolve()
    info = probe_media(path)
    stream = next(
        (
            item for item in info["subtitle_streams"]
            if item["index"] == subtitle_stream_index
        ),
        None,
    )
    if stream is None:
        raise ValueError(
            f"Subtitle stream {subtitle_stream_index} was not found in {path.name}."
        )
    if stream["codec"] != "hdmv_pgs_subtitle":
        raise ValueError(
            f"Subtitle stream {subtitle_stream_index} uses '{stream['codec']}', not PGS."
        )

    if importlib.util.find_spec("pgsrip") is None:
        raise RuntimeError(
            "PGS OCR is not installed. Run 'python -m pip install -r requirements-ocr.txt' "
            "inside the project's virtual environment, then restart AnimeSubtitle."
        )

    directory = Path(output_dir) if output_dir is not None else OUTPUT_DIR
    directory = directory.expanduser().resolve()
    directory.mkdir(parents=True, exist_ok=True)

    if project_path is not None:
        project_root = Path(project_path).expanduser().resolve()
        if not (project_root / "project.json").is_file():
            raise ValueError("The active project path does not contain project.json.")
        work_parent = project_root / "temp"
    elif directory.name.casefold() == "exports" and (directory.parent / "project.json").is_file():
        work_parent = directory.parent / "temp"
    else:
        work_parent = directory
    work_parent.mkdir(parents=True, exist_ok=True)
    work_dir = Path(tempfile.mkdtemp(prefix="pgs_ocr_", dir=work_parent))
    safe_language = language.lower()
    sup_path = work_dir / f"track_{subtitle_stream_index}.{safe_language}.sup"
    try:
        extract_command = [
            _require_binary("ffmpeg"),
            "-nostdin",
            "-hide_banner",
            "-loglevel", "error",
            "-y",
            "-i", str(path),
            "-map", f"0:{subtitle_stream_index}",
            "-c:s", "copy",
            "-f", "sup",
            str(sup_path),
        ]
        returncode, _, stderr = _run_cancellable(
            extract_command,
            label="FFmpeg (PGS extraction)",
            timeout=FFMPEG_TIMEOUT_SECONDS,
            should_cancel=should_cancel,
            cleanup=lambda: sup_path.unlink(missing_ok=True),
        )
        if _is_cancelled(should_cancel):
            raise OperationCancelledError("PGS OCR cancelled by user.")
        if returncode != 0:
            raise RuntimeError(
                f"FFmpeg could not extract PGS stream {subtitle_stream_index}: "
                f"{stderr.strip() or 'no diagnostic output'}"
            )
        if not sup_path.is_file() or sup_path.stat().st_size == 0:
            raise RuntimeError("FFmpeg produced an empty PGS/SUP subtitle file.")

        ocr_command = [
            sys.executable,
            "-m", "pgsrip",
            "--language", language,
            "--engine", "rapidocr",
            "--workers", "1",
            "--no-post-processor",
            str(sup_path),
        ]
        returncode, _, stderr = _run_cancellable(
            ocr_command,
            label="PGS subtitle OCR",
            timeout=FFMPEG_TIMEOUT_SECONDS,
            should_cancel=should_cancel,
        )
        if _is_cancelled(should_cancel):
            raise OperationCancelledError("PGS OCR cancelled by user.")
        if returncode != 0:
            raise RuntimeError(
                "PGS OCR failed. Check the language code and internet connection for the first "
                f"OCR model download. Details: {stderr.strip() or 'no diagnostic output'}"
            )

        recognized_srt = sup_path.with_suffix(".srt")
        if not recognized_srt.is_file() or recognized_srt.stat().st_size == 0:
            raise RuntimeError(
                "PGS OCR did not produce any subtitle text. The track may contain no readable cues "
                "or the selected OCR language may be incorrect."
            )

        base = f"{path.stem}_subtitle_stream{subtitle_stream_index}_{safe_language}"
        fd, temporary_name = tempfile.mkstemp(
            prefix=".animesubtitle_ocr_", suffix=".srt.tmp", dir=directory
        )
        temporary_output = Path(temporary_name)
        try:
            with os.fdopen(fd, "wb") as target, recognized_srt.open("rb") as source:
                shutil.copyfileobj(source, target)
                target.flush()
                os.fsync(target.fileno())

            suffix = 1
            while True:
                name = f"{base}.srt" if suffix == 1 else f"{base}_{suffix}.srt"
                destination = directory / name
                try:
                    os.link(temporary_output, destination)
                    if _is_cancelled(should_cancel):
                        destination.unlink(missing_ok=True)
                        raise OperationCancelledError("PGS OCR cancelled by user.")
                    return destination
                except FileExistsError:
                    suffix += 1
        finally:
            temporary_output.unlink(missing_ok=True)
    finally:
        # Keep SUP/OCR intermediates for inspection and explicit cleanup.
        pass
