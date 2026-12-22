"""Windows desktop entry point and video transcription orchestrator.

Coordinates audio extraction, the selected transcription engine, and subtitle
export. Running this module launches the graphical application.
"""

from __future__ import annotations

import gc
import math
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterator

_MODULE_IMPORT_STARTED = time.perf_counter()

from config import (
    DEFAULT_LANGUAGE,
    DEFAULT_MODEL,
    CLOUDFLARE_CONNECT_TIMEOUT_SECONDS,
    CLOUDFLARE_READ_TIMEOUT_SECONDS,
    CLOUDFLARE_RETRY_COUNT,
    OUTPUT_DIR,
    SUPPORTED_LANGUAGES,
    validate_config,
)
from core.exceptions import OperationCancelledError
from core.projects import build_resume_fingerprint, resume_checkpoint_matches
from core.pipeline import TranscriptionPipeline
from engines.cloudflare import CloudflareEngine, CloudflareTransientError
from engines.offline import OfflineEngine
from subtitle.srt import save_srt
from subtitle.txt import save_txt
from subtitle.vtt import save_vtt
from subtitle.quality import analyze_subtitles
from utils.audio import extract_audio, split_audio
from utils.model_manager import find_cached_model
from utils.hardware import validate_device_selection
from utils.logger import get_logger, setup_logging

MODULE_IMPORT_SECONDS = time.perf_counter() - _MODULE_IMPORT_STARTED

SUPPORTED_ENGINES = ("offline", "cloudflare")


class PerformanceTracker:
    """Collect elapsed time for each major processing stage."""

    def __init__(self) -> None:
        self.timings: dict[str, float] = {}

    @contextmanager
    def measure(self, name: str) -> Iterator[None]:
        started = time.perf_counter()
        try:
            yield
        finally:
            self.timings[name] = self.timings.get(name, 0.0) + (
                    time.perf_counter() - started
            )

    def snapshot(self) -> dict[str, float]:
        return {name: round(seconds, 4) for name, seconds in self.timings.items()}


def _validate_video_path(video_path: str | Path) -> Path:
    if not isinstance(video_path, (str, Path)):
        raise TypeError("video_path must be a string or pathlib.Path.")

    path = Path(video_path).expanduser().resolve()
    if not path.exists():
        raise FileNotFoundError(f"Video file not found: {path}")
    if not path.is_file():
        raise ValueError(f"Selected video path is not a file: {path}")
    return path


def _validate_segments(segments: Any) -> list[dict[str, Any]]:
    if not isinstance(segments, list):
        raise TypeError("Transcription result 'segments' must be a list.")
    if not segments:
        raise ValueError("The transcription engine returned no subtitle segments.")

    valid_segments: list[dict[str, Any]] = []
    for index, segment in enumerate(segments, start=1):
        if not isinstance(segment, dict):
            raise TypeError(f"Subtitle segment {index} is not a dictionary.")

        try:
            raw_start = segment["start"]
            raw_end = segment["end"]
            if isinstance(raw_start, bool) or isinstance(raw_end, bool):
                raise ValueError("Boolean values are not valid timestamps.")
            start = float(raw_start)
            end = float(raw_end)
            text = segment["text"]
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"Subtitle segment {index} has invalid fields.") from exc

        if not math.isfinite(start) or not math.isfinite(end):
            raise ValueError(f"Subtitle segment {index} has a non-finite timestamp.")
        if start < 0 or end <= start:
            raise ValueError(f"Subtitle segment {index} has an invalid time range.")
        if not isinstance(text, str) or not text.strip():
            raise ValueError(f"Subtitle segment {index} has empty or invalid text.")

        normalized = dict(segment)
        normalized["start"] = start
        normalized["end"] = end
        normalized["text"] = text.strip()
        valid_segments.append(normalized)

    valid_segments.sort(key=lambda item: (item["start"], item["end"]))
    return valid_segments


def _project_working_directories(
    output_dir: str | Path | None, project_path: str | Path | None = None
) -> tuple[Path, Path]:
    """Return persistent intermediate directories for an active project.

    Standalone runs retain the legacy OUTPUT_DIR behaviour. GUI projects use
    their dedicated audio/ and chunks/ folders so the project cleanup UI can
    inventory retained intermediates without touching unrelated user files.
    """
    project_dir = Path(project_path).expanduser().resolve() if project_path else None
    if project_dir is not None and not (project_dir / "project.json").is_file():
        raise ValueError("The active project path does not contain project.json.")
    if project_dir is None and output_dir is not None:
        selected = Path(output_dir).expanduser().resolve()
        project_dir = selected.parent if selected.name.casefold() == "exports" else None
    if project_dir is not None and (project_dir / "project.json").is_file():
        audio_dir = project_dir / "audio"
        chunks_dir = project_dir / "chunks"
        audio_dir.mkdir(parents=True, exist_ok=True)
        chunks_dir.mkdir(parents=True, exist_ok=True)
        return audio_dir, chunks_dir
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    return OUTPUT_DIR, OUTPUT_DIR


def _next_output_path(video_path: Path, engine_name: str, output_dir: Path) -> Path:
    """Return a collision-free SRT path for compatibility with existing callers."""
    return _next_output_paths(video_path, engine_name, output_dir, ("srt",))["srt"]


def _next_output_paths(
    video_path: Path,
    engine_name: str,
    output_dir: Path,
    formats: tuple[str, ...],
) -> dict[str, Path]:
    """Choose one shared basename without overwriting existing exports."""
    output_dir.mkdir(parents=True, exist_ok=True)
    base_name = f"{video_path.stem}_{engine_name}_subtitles"
    suffix = 1
    while True:
        stem = base_name if suffix == 1 else f"{base_name}_{suffix}"
        paths = {fmt: output_dir / f"{stem}.{fmt}" for fmt in formats}
        if not any(path.exists() for path in paths.values()):
            return paths
        suffix += 1


def _resolve_language(
        engine_name: str,
        language: str | None,
) -> str | None:
    """Validate and normalize the requested language for the chosen engine."""
    if language is None:
        return None

    if not isinstance(language, str):
        raise TypeError("language must be a string or None.")

    normalized = language.strip().lower()
    if normalized in ("", "auto"):
        return None

    if normalized not in SUPPORTED_LANGUAGES:
        supported = ", ".join(SUPPORTED_LANGUAGES)
        raise ValueError(
            f"Unsupported language '{language}'. Use one of: {supported}, or 'auto'."
        )

    if engine_name == "cloudflare":
        # The Cloudflare Whisper endpoint used here performs automatic
        # language detection only. Force selection is not supported.
        return None

    return normalized


def process_video(
        video_path: str | Path,
        engine_name: str = "offline",
        model_size: str = DEFAULT_MODEL,
        device: str = "cpu",
        compute_type: str = "int8",
        language: str | None = DEFAULT_LANGUAGE,
        initial_prompt: str | None = None,
        chunk_length: float = 30,
        overlap: float = 3,
        output_dir: str | Path | None = None,
        export_formats: tuple[str, ...] = ("srt",),
        audio_stream_index: int | None = None,
        progress_callback: Callable[[str, int, int], None] | None = None,
        should_cancel: Callable[[], bool] | None = None,
        resume_checkpoint: dict[str, Any] | None = None,
        checkpoint_callback: Callable[[dict[str, Any] | None], None] | None = None,
        review_callback: Callable[[dict[str, Any]], bool] | None = None,
        project_path: str | Path | None = None,
        cloudflare_retry_count: int = CLOUDFLARE_RETRY_COUNT,
        cloudflare_connect_timeout: float = CLOUDFLARE_CONNECT_TIMEOUT_SECONDS,
        cloudflare_read_timeout: float = CLOUDFLARE_READ_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Transcribe a video and save a new SRT file.

    ``progress_callback`` is called as ``callback(stage, current, total)``
    where ``total`` is 0 when unknown. ``should_cancel`` is polled before each
    chunk and during FFmpeg calls; returning True aborts with
    ``OperationCancelledError``. When supplied, ``review_callback`` receives
    the completed transcript and quality report before any subtitle is written;
    it must return True to approve the requested exports.
    """
    total_started = time.perf_counter()
    tracker = PerformanceTracker()
    logger = get_logger("main")

    def notify(stage: str, current: int = 0, total: int = 0) -> None:
        if callable(progress_callback):
            try:
                progress_callback(stage, current, total)
            except Exception:
                pass

    def check_cancel(stage_label: str) -> None:
        """Raise OperationCancelledError if the caller requested cancellation.

        Logs once per detected cancellation so post-mortem logs show exactly
        which stage was about to run when the user pressed Cancel.
        """
        if not callable(should_cancel):
            return
        try:
            if should_cancel():
                logger.info("Cancellation detected before %s.", stage_label)
                raise OperationCancelledError("Cancelled by user.")
        except OperationCancelledError:
            raise
        except Exception:
            # A broken cancel callback must never break processing.
            pass

    video = _validate_video_path(video_path)
    engine_name = str(engine_name).strip().lower()
    if engine_name not in SUPPORTED_ENGINES:
        raise ValueError(
            f"Unknown engine '{engine_name}'. Choose: {', '.join(SUPPORTED_ENGINES)}."
        )

    if isinstance(export_formats, str):
        raise TypeError("export_formats must be an iterable of format names, not a string.")
    try:
        requested_formats = tuple(str(value).strip().lower() for value in export_formats)
    except TypeError as exc:
        raise TypeError("export_formats must be an iterable of format names.") from exc
    supported_formats = ("srt", "vtt", "txt")
    if not requested_formats:
        raise ValueError("Select at least one subtitle export format.")
    if len(set(requested_formats)) != len(requested_formats):
        raise ValueError("Subtitle export formats must not contain duplicates.")
    invalid_formats = [fmt for fmt in requested_formats if fmt not in supported_formats]
    if invalid_formats:
        raise ValueError(
            f"Unsupported export format(s): {', '.join(invalid_formats)}. "
            f"Choose from: {', '.join(supported_formats)}."
        )
    selected_formats = tuple(fmt for fmt in supported_formats if fmt in requested_formats)
    if audio_stream_index is not None:
        if isinstance(audio_stream_index, bool) or not isinstance(audio_stream_index, int):
            raise TypeError("audio_stream_index must be an integer or None.")
        if audio_stream_index < 0:
            raise ValueError("audio_stream_index cannot be negative.")

    try:
        chunk_length = float(chunk_length)
        overlap = float(overlap)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("chunk_length and overlap must be numeric values.") from exc

    if not math.isfinite(chunk_length) or chunk_length <= 0:
        raise ValueError("chunk_length must be a positive finite number.")
    if not math.isfinite(overlap) or overlap < 0:
        raise ValueError("overlap must be a finite non-negative number.")
    if overlap >= chunk_length:
        raise ValueError("overlap must be smaller than chunk_length.")
    if initial_prompt is not None and not isinstance(initial_prompt, str):
        raise TypeError("initial_prompt must be a string or None.")

    effective_language = _resolve_language(engine_name, language)

    logger.info(
        "process_video started: video=%s engine=%s model=%s device=%s "
        "compute_type=%s language=%s chunk=%.1fs overlap=%.1fs",
        video.name,
        engine_name,
        model_size,
        device if engine_name == "offline" else "cloud",
        compute_type if engine_name == "offline" else "n/a",
        effective_language or "auto",
        chunk_length,
        overlap,
    )

    notify("audio_extraction", 0, 0)
    check_cancel("audio extraction")
    audio_work_dir, chunk_work_dir = _project_working_directories(output_dir, project_path)
    audio_destination = audio_work_dir / f"{video.stem}_audio_{uuid.uuid4().hex}.wav"
    with tracker.measure("audio_extraction"):
        audio_path = extract_audio(
            video,
            output_path=audio_destination,
            should_cancel=should_cancel,
            audio_stream_index=audio_stream_index,
        )
    audio_path = Path(audio_path).expanduser().resolve()
    if not audio_path.exists() or not audio_path.is_file():
        raise RuntimeError("Audio extraction did not produce a valid audio file.")
    logger.info("Audio extracted: %s", audio_path.name)

    notify("audio_chunking", 0, 0)
    check_cancel("audio chunking")
    with tracker.measure("audio_chunking"):
        chunks = split_audio(
            audio_path,
            chunk_length=float(chunk_length),
            overlap=float(overlap),
            output_dir=chunk_work_dir,
            should_cancel=should_cancel,
        )
    # PRD policy: retain extracted audio and chunks by default. Cleanup must
    # only happen through an explicit, confirmed user action in the project UI.
    if not chunks:
        raise RuntimeError("Audio splitting produced no chunks.")
    logger.info("Audio split into %d chunks", len(chunks))

    total_chunks = len(chunks)
    try:
        fingerprint_settings = {
            "engine": engine_name,
            "model_size": model_size if engine_name == "offline" else None,
            "device": device if engine_name == "offline" else None,
            "compute_type": compute_type if engine_name == "offline" else None,
            "language": effective_language if engine_name == "offline" else None,
            "initial_prompt": initial_prompt if engine_name == "offline" else None,
            "chunk_length": chunk_length,
            "overlap": overlap,
            "audio_stream_index": audio_stream_index,
        }
        fingerprint = build_resume_fingerprint(video, fingerprint_settings)
    
        completed_records: dict[int, dict[str, Any]] = {}
        if resume_checkpoint is not None:
            saved_total_chunks = resume_checkpoint.get("total_chunks")
            if (
                isinstance(saved_total_chunks, bool)
                or not isinstance(saved_total_chunks, int)
                or saved_total_chunks != total_chunks
            ):
                raise ValueError(
                    "The saved resume checkpoint has a different chunk count. "
                    "Clear it and start from the beginning."
                )
            if not resume_checkpoint_matches(resume_checkpoint, fingerprint):
                raise ValueError(
                    "The saved resume checkpoint does not match this media file or "
                    "the selected transcription settings. Clear the checkpoint and "
                    "start a new transcription."
                )
            raw_completed = resume_checkpoint.get("completed_chunks")
            if not isinstance(raw_completed, list):
                raise ValueError("The saved resume checkpoint has invalid chunk records.")
            for record in raw_completed:
                if not isinstance(record, dict):
                    raise ValueError("The saved resume checkpoint contains an invalid chunk.")
                index = record.get("index")
                if (
                    isinstance(index, bool)
                    or not isinstance(index, int)
                    or index < 0
                    or index >= total_chunks
                    or not isinstance(record.get("segments"), list)
                    or not isinstance(record.get("report"), dict)
                ):
                    raise ValueError("The saved resume checkpoint contains an invalid chunk record.")
                if index in completed_records:
                    raise ValueError("The saved resume checkpoint contains a duplicate chunk index.")
                chunk = chunks[index]
                try:
                    saved_start = float(record.get("start"))
                    saved_end = float(record.get("end"))
                    actual_start = float(chunk["start"])
                    actual_end = float(chunk["end"])
                except (TypeError, ValueError, KeyError) as exc:
                    raise ValueError("The saved resume checkpoint has invalid chunk timing.") from exc
                if (
                    not math.isfinite(saved_start)
                    or not math.isfinite(saved_end)
                    or not math.isfinite(actual_start)
                    or not math.isfinite(actual_end)
                    or saved_start < 0
                    or saved_end <= saved_start
                    or actual_end <= actual_start
                ):
                    raise ValueError("The saved resume checkpoint has non-finite or invalid chunk timing.")
                if abs(saved_start - actual_start) > 0.002 or abs(saved_end - actual_end) > 0.002:
                    raise ValueError(
                        "The saved resume checkpoint chunk boundaries do not match "
                        "the newly extracted media chunks."
                    )
                completed_records[index] = record
    
    except BaseException:
        # Keep generated intermediates for inspection/recovery; never clean
        # project temporary files implicitly on validation errors.
        raise

    checkpoint_state: dict[str, Any] = {
        "version": 1,
        "fingerprint": fingerprint,
        "total_chunks": total_chunks,
        "completed_chunks": [
            completed_records[index] for index in sorted(completed_records)
        ],
    }
    checkpoint_error: Exception | None = None

    def persist_checkpoint(payload: dict[str, Any] | None) -> None:
        nonlocal checkpoint_error
        if not callable(checkpoint_callback):
            return
        try:
            checkpoint_callback(payload)
            checkpoint_error = None
        except Exception as exc:
            checkpoint_error = exc
            logger.exception("Could not persist transcription checkpoint.")

    def on_chunk_result(record: dict[str, Any]) -> None:
        index = record.get("index")
        if isinstance(index, bool) or not isinstance(index, int):
            raise ValueError("Transcription engine returned a chunk checkpoint with no valid index.")
        if index < 0 or index >= total_chunks:
            raise ValueError("Transcription engine returned an out-of-range chunk checkpoint.")
        completed_records[index] = record
        checkpoint_state["completed_chunks"] = [
            completed_records[item] for item in sorted(completed_records)
        ]
        persist_checkpoint(dict(checkpoint_state))

    chunk_progress = {"count": 0}

    def chunk_callback() -> None:
        # Completed chunks from a previous run are counted as finished too.
        chunk_progress["count"] = min(chunk_progress["count"] + 1, total_chunks)
        notify("transcription", chunk_progress["count"], total_chunks)

    try:
        if engine_name == "offline":
            notify("offline_model_loading", 0, 0)
            offline_engine = OfflineEngine(
                model_size=model_size,
                device=device,
                compute_type=compute_type,
            )
            try:
                with tracker.measure("offline_model_loading"):
                    offline_engine.load_model()

                check_cancel("offline transcription")
                logger.info(
                    "Starting offline transcription (%d chunks; resuming %d)",
                    total_chunks,
                    len(completed_records),
                )
                with tracker.measure("offline_transcription"):
                    result = TranscriptionPipeline(offline_engine).run(
                        chunks,
                        language=effective_language,
                        initial_prompt=initial_prompt,
                        on_chunk_done=chunk_callback,
                        should_cancel=should_cancel,
                        completed_chunks=(
                            list(completed_records.values()) if completed_records else None
                        ),
                        on_chunk_result=(
                            on_chunk_result if callable(checkpoint_callback) else None
                        ),
                    )
            finally:
                try:
                    offline_engine.unload_model()
                except Exception:
                    pass
                del offline_engine
                gc.collect()

        else:
            check_cancel("cloudflare transcription")
            logger.info(
                "Starting Cloudflare transcription (%d chunks; resuming %d)",
                total_chunks,
                len(completed_records),
            )
            fallback_reason: str | None = None
            try:
                with CloudflareEngine(
                    timeout=(cloudflare_connect_timeout, cloudflare_read_timeout),
                    retry_count=cloudflare_retry_count,
                ) as cloudflare_engine:
                    with tracker.measure("cloudflare_transcription"):
                        result = TranscriptionPipeline(cloudflare_engine).run(
                            chunks,
                            on_chunk_done=chunk_callback,
                            should_cancel=should_cancel,
                            completed_chunks=(
                                list(completed_records.values()) if completed_records else None
                            ),
                            on_chunk_result=(
                                on_chunk_result if callable(checkpoint_callback) else None
                            ),
                        )
            except CloudflareTransientError as cloud_error:
                check_cancel("offline fallback")
                try:
                    cached_model = find_cached_model(model_size)
                except Exception as model_error:
                    raise RuntimeError(
                        "Cloudflare became unavailable after its retry limit, and the "
                        f"selected offline model could not be validated: {model_error}"
                    ) from cloud_error
                if cached_model is None:
                    raise RuntimeError(
                        "Cloudflare became unavailable after its retry limit. No "
                        f"compatible local '{model_size}' model is installed; install "
                        "a model with explicit consent or restart using Offline."
                    ) from cloud_error
                try:
                    validate_device_selection(device, compute_type)
                except RuntimeError as device_error:
                    raise RuntimeError(
                        "Cloudflare became unavailable, but the selected offline "
                        f"device/compute mode is not available: {device_error}"
                    ) from cloud_error

                fallback_reason = str(cloud_error)
                logger.warning(
                    "Cloudflare unavailable after retries; switching to installed "
                    "offline model '%s'.",
                    model_size,
                )
                notify("engine_fallback", 0, 0)
                engine_name = "offline"
                effective_language = _resolve_language(engine_name, language)
                fingerprint_settings.update({
                    "engine": "offline",
                    "model_size": model_size,
                    "device": device,
                    "compute_type": compute_type,
                    "language": effective_language,
                    "initial_prompt": initial_prompt,
                })
                fingerprint = build_resume_fingerprint(video, fingerprint_settings)
                checkpoint_state["fingerprint"] = fingerprint
                checkpoint_state["completed_chunks"] = [
                    completed_records[index] for index in sorted(completed_records)
                ]
                persist_checkpoint(dict(checkpoint_state))

                offline_engine = OfflineEngine(
                    model_size=model_size,
                    device=device,
                    compute_type=compute_type,
                )
                try:
                    notify("offline_model_loading", 0, 0)
                    with tracker.measure("offline_model_loading"):
                        offline_engine.load_model()
                    check_cancel("offline fallback transcription")
                    with tracker.measure("offline_transcription"):
                        result = TranscriptionPipeline(offline_engine).run(
                            chunks,
                            language=effective_language,
                            initial_prompt=initial_prompt,
                            on_chunk_done=chunk_callback,
                            should_cancel=should_cancel,
                            completed_chunks=(
                                list(completed_records.values()) if completed_records else None
                            ),
                            on_chunk_result=(
                                on_chunk_result if callable(checkpoint_callback) else None
                            ),
                        )
                finally:
                    try:
                        offline_engine.unload_model()
                    except Exception:
                        pass
                    del offline_engine
                    gc.collect()
                result["engine_fallback"] = True
                result["fallback_reason"] = fallback_reason
    except Exception:
        # If all chunks were checkpointed but the engine failed before export,
        # there is nothing useful left to resume; avoid a permanent no-op run.
        if len(completed_records) >= total_chunks:
            persist_checkpoint(None)
        raise
    finally:
        # Temporary audio chunks are retained after success, cancellation,
        # and failure. Explicit cleanup belongs to the project-management UI.
        pass

    if checkpoint_error is not None:
        raise RuntimeError(
            f"Transcription completed a chunk but its resume checkpoint could not "
            f"be saved: {checkpoint_error}"
        ) from checkpoint_error

    if not isinstance(result, dict):
        raise TypeError("Transcription engine returned an invalid result object.")

    engine_segments = result.get("segments")
    if not engine_segments:
        errors = result.get("errors", [])
        if errors:
            first_error = errors[0]
            if isinstance(first_error, dict):
                detail = first_error.get("error", "Unknown transcription error")
            else:
                detail = str(first_error)
            raise RuntimeError(
                f"No subtitle segments were generated. "
                f"{len(errors)} chunk(s) failed. First error: {detail}"
            )
        raise RuntimeError("The transcription engine returned no subtitle segments.")

    returned_records = result.get("completed_chunks")
    if isinstance(returned_records, list):
        for record in returned_records:
            if not isinstance(record, dict):
                continue
            index = record.get("index")
            if (
                isinstance(index, int)
                and not isinstance(index, bool)
                and 0 <= index < total_chunks
            ):
                completed_records[index] = record

    errors = result.get("errors")
    has_chunk_errors = isinstance(errors, list) and bool(errors)
    if has_chunk_errors or len(completed_records) < total_chunks:
        result["resume_checkpoint"] = dict(checkpoint_state)
        result["resume_checkpoint"]["completed_chunks"] = [
            completed_records[index] for index in sorted(completed_records)
        ]
        result["completed_chunk_count"] = len(completed_records)
        result["total_chunks"] = total_chunks
        persist_checkpoint(result["resume_checkpoint"])
    else:
        result["resume_checkpoint"] = None
        result["completed_chunk_count"] = total_chunks
        result["total_chunks"] = total_chunks

    raw_segments = result.get("raw_segments")
    if not isinstance(raw_segments, list):
        # Compatibility with older engine integrations.
        raw_segments = [dict(item) if isinstance(item, dict) else item
                        for item in engine_segments]

    check_cancel("segment validation")
    notify("validating", total_chunks, total_chunks)
    segments = _validate_segments(engine_segments)
    quality_report = analyze_subtitles(
        segments,
        engine_quality=result.get("quality_summary"),
    )
    destination_dir = Path(output_dir) if output_dir is not None else OUTPUT_DIR
    destination_dir = destination_dir.expanduser().resolve()
    output_paths = _next_output_paths(video, engine_name, destination_dir, selected_formats)
    primary_format = "srt" if "srt" in selected_formats else selected_formats[0]
    output_path = output_paths[primary_format]

    tracker.timings["main_module_import"] = MODULE_IMPORT_SECONDS
    result.update({
        "raw_segments": raw_segments,
        "segments": segments,
        "quality_report": quality_report,
        "output_paths": {
            output_format: str(path) for output_format, path in output_paths.items()
        },
        "audio_stream_index": audio_stream_index,
        "engine": engine_name,
        "device": device if engine_name == "offline" else None,
        "compute_type": compute_type if engine_name == "offline" else None,
        "requested_language": language,
        "effective_language": effective_language,
        "video_path": str(video),
        "audio_path": str(audio_path.resolve()),
        "output_path": str(output_path),
        "export_pending": callable(review_callback),
    })

    if callable(review_callback):
        check_cancel("pre-export review")
        with tracker.measure("pre_export_review"):
            approved = bool(review_callback(result))
        if not approved:
            # Keep completed chunk checkpoints on disk so the user can retry
            # export without repeating model inference.
            result["export_approved"] = False
            result["proposed_output_paths"] = dict(result["output_paths"])
            result["output_paths"] = {}
            result["output_path"] = None
            result["export_pending"] = False
            tracker.timings["total_process"] = time.perf_counter() - total_started
            result["performance"] = tracker.snapshot()
            return result

    writers = {"srt": save_srt, "vtt": save_vtt, "txt": save_txt}
    check_cancel("subtitle export")
    notify("exporting", total_chunks, total_chunks)
    with tracker.measure("subtitle_export"):
        for output_format in selected_formats:
            export_segments = raw_segments if output_format == "txt" else segments
            writers[output_format](export_segments, output_paths[output_format])
            output_file = output_paths[output_format]
            if not output_file.is_file() or output_file.stat().st_size == 0:
                raise RuntimeError(
                    f"{output_format.upper()} export did not create a non-empty file."
                )

    # Keep a complete checkpoint until every requested export is safely written.
    # An export failure can then be retried without repeating model inference.
    if result.get("resume_checkpoint") is None:
        persist_checkpoint(None)

    result["export_approved"] = True
    result["export_pending"] = False
    tracker.timings["total_process"] = time.perf_counter() - total_started
    result["performance"] = tracker.snapshot()

    logger.info(
        "process_video finished: %d segments, %.1fs total → %s",
        len(segments),
        tracker.timings["total_process"],
        output_path.name,
    )

    # The worker emits its own ``done`` event with the full result; no extra
    # ``notify("done")`` is sent here to avoid double-updating the UI.
    return result


def _check_config_or_warn() -> None:
    problems = validate_config()
    logger = get_logger("main")
    for problem in problems:
        logger.warning("Configuration issue: %s", problem)


def main() -> int:
    """Launch the Windows desktop application."""
    setup_logging()
    _check_config_or_warn()

    from gui.interface import run_gui

    run_gui()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
