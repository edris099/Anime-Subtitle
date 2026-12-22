"""Application entry point and transcription orchestrator for AnimeSubtitle.

Coordinates video audio extraction, the selected transcription engine, and
SRT export. Running this module without a video path launches the desktop GUI;
passing a video path (or using ``--cli``) runs the command-line workflow.
"""

from __future__ import annotations

import argparse
import gc
import math
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Iterator

_MODULE_IMPORT_STARTED = time.perf_counter()

from config import (
    DEFAULT_LANGUAGE,
    DEFAULT_MODEL,
    OUTPUT_DIR,
    SUPPORTED_LANGUAGES,
    validate_config,
)
from core.exceptions import OperationCancelledError
from core.pipeline import TranscriptionPipeline
from engines.cloudflare import CloudflareEngine
from engines.offline import OfflineEngine
from subtitle.srt import save_srt
from utils.audio import cleanup_chunks, extract_audio, split_audio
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


def _next_output_path(video_path: Path, engine_name: str, output_dir: Path) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    base_name = f"{video_path.stem}_{engine_name}_subtitles"
    candidate = output_dir / f"{base_name}.srt"
    suffix = 2

    while candidate.exists():
        candidate = output_dir / f"{base_name}_{suffix}.srt"
        suffix += 1

    return candidate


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
        language: str | None = DEFAULT_LANGUAGE,
        initial_prompt: str | None = None,
        chunk_length: float = 30,
        overlap: float = 3,
        output_dir: str | Path | None = None,
        progress_callback: Callable[[str, int, int], None] | None = None,
        should_cancel: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    """Transcribe a video and save a new SRT file.

    ``progress_callback`` is called as ``callback(stage, current, total)``
    where ``total`` is 0 when unknown. ``should_cancel`` is polled before each
    chunk and during FFmpeg calls; returning True aborts with
    ``OperationCancelledError``.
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
        "process_video started: video=%s engine=%s model=%s language=%s "
        "chunk=%.1fs overlap=%.1fs",
        video.name,
        engine_name,
        model_size,
        effective_language or "auto",
        chunk_length,
        overlap,
    )

    notify("audio_extraction", 0, 0)
    check_cancel("audio extraction")
    with tracker.measure("audio_extraction"):
        audio_path = extract_audio(video, should_cancel=should_cancel)
    audio_path = Path(audio_path).expanduser().resolve()
    if not audio_path.exists() or not audio_path.is_file():
        raise RuntimeError("Audio extraction did not produce a valid audio file.")
    logger.info("Audio extracted: %s", audio_path.name)

    notify("audio_chunking", 0, 0)
    try:
        check_cancel("audio chunking")
        with tracker.measure("audio_chunking"):
            chunks = split_audio(
                audio_path,
                chunk_length=float(chunk_length),
                overlap=float(overlap),
                should_cancel=should_cancel,
            )
    finally:
        # The chunks are independent WAVs; the extracted intermediate is no
        # longer needed after splitting (also clean it when splitting fails).
        try:
            audio_path.unlink(missing_ok=True)
        except OSError:
            logger.warning("Could not remove temporary extracted audio: %s", audio_path.name)
    if not chunks:
        raise RuntimeError("Audio splitting produced no chunks.")
    logger.info("Audio split into %d chunks", len(chunks))

    total_chunks = len(chunks)
    chunk_progress = {"count": 0}

    def chunk_callback() -> None:
        # Defensive clamp: if an engine ever calls on_chunk_done more than
        # once per chunk, the progress bar must never exceed 100%.
        chunk_progress["count"] = min(chunk_progress["count"] + 1, total_chunks)
        notify("transcription", chunk_progress["count"], total_chunks)

    try:
        if engine_name == "offline":
            notify("offline_model_loading", 0, 0)
            offline_engine = OfflineEngine(model_size=model_size)
            try:
                with tracker.measure("offline_model_loading"):
                    offline_engine.load_model()

                check_cancel("offline transcription")
                logger.info("Starting offline transcription (%d chunks)", total_chunks)
                with tracker.measure("offline_transcription"):
                    result = TranscriptionPipeline(offline_engine).run(
                        chunks,
                        language=effective_language,
                        initial_prompt=initial_prompt,
                        on_chunk_done=chunk_callback,
                        should_cancel=should_cancel,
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
            logger.info("Starting Cloudflare transcription (%d chunks)", total_chunks)
            with CloudflareEngine() as cloudflare_engine:
                with tracker.measure("cloudflare_transcription"):
                    result = TranscriptionPipeline(cloudflare_engine).run(
                        chunks,
                        on_chunk_done=chunk_callback,
                        should_cancel=should_cancel,
                    )
    finally:
        cleanup_chunks(chunks)

    if not isinstance(result, dict):
        raise TypeError("Transcription engine returned an invalid result object.")

    raw_segments = result.get("segments")
    if not raw_segments:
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

    check_cancel("segment validation")
    notify("validating", total_chunks, total_chunks)
    segments = _validate_segments(raw_segments)
    destination_dir = Path(output_dir) if output_dir is not None else OUTPUT_DIR
    destination_dir = destination_dir.expanduser().resolve()
    output_path = _next_output_path(video, engine_name, destination_dir)

    check_cancel("SRT export")
    notify("exporting", total_chunks, total_chunks)
    with tracker.measure("srt_export"):
        save_srt(segments, output_path)
        if not output_path.is_file() or output_path.stat().st_size == 0:
            raise RuntimeError("SRT export did not create a non-empty output file.")

    tracker.timings["main_module_import"] = MODULE_IMPORT_SECONDS
    tracker.timings["total_process"] = time.perf_counter() - total_started

    result["segments"] = segments
    result["engine"] = engine_name
    result["requested_language"] = language
    result["effective_language"] = effective_language
    result["video_path"] = str(video)
    result["audio_path"] = str(audio_path.resolve())
    result["output_path"] = str(output_path)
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


def _ask_for_engine() -> str:
    print("\nموتور پردازش را انتخاب کن:")
    print("  1) آفلاین (Faster-Whisper)")
    print("  2) آنلاین (Cloudflare)")
    choice = input("انتخاب [1]: ").strip() or "1"
    if choice == "1":
        return "offline"
    if choice == "2":
        return "cloudflare"
    raise ValueError("انتخاب موتور نامعتبر است؛ عدد ۱ یا ۲ را وارد کن.")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Transcribe a video and export subtitles as an SRT file."
    )
    parser.add_argument("video", nargs="?", help="Path to the source video file.")
    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument(
        "--gui",
        action="store_true",
        help="Launch the graphical user interface (the default when no video is given).",
    )
    mode_group.add_argument(
        "--cli",
        action="store_true",
        help="Use the command-line workflow; prompt for a video path when omitted.",
    )
    parser.add_argument(
        "--engine",
        choices=SUPPORTED_ENGINES,
        help="Transcription engine: offline or cloudflare.",
    )
    parser.add_argument(
        "--model",
        default=DEFAULT_MODEL,
        help=f"Offline Faster-Whisper model (default: {DEFAULT_MODEL}).",
    )
    parser.add_argument(
        "--language",
        choices=("auto",) + tuple(SUPPORTED_LANGUAGES),
        default="auto",
        help="Recognition language (default: auto).",
    )
    parser.add_argument(
        "--prompt",
        default=None,
        help="Optional vocabulary/context prompt for offline recognition.",
    )
    parser.add_argument(
        "--chunk-length",
        type=float,
        default=30,
        help="Audio chunk length in seconds (default: 30).",
    )
    parser.add_argument(
        "--overlap",
        type=float,
        default=3,
        help="Overlap between chunks in seconds (default: 3).",
    )
    parser.add_argument(
        "--output-dir",
        default=None,
        help="Optional directory for generated SRT files.",
    )
    return parser


def _format_error_line(error: Any) -> str:
    """Format one error record from ``result['errors']`` consistently."""
    if not isinstance(error, dict):
        return f"  {error}"

    chunk = error.get("chunk", "?")
    message = error.get("error", "Unknown error")
    error_type = error.get("error_type")
    status_code = error.get("status_code")

    parts = [f"  قطعه {chunk}:"]
    if error_type:
        parts.append(f"[{error_type}]")
    if status_code is not None:
        parts.append(f"(HTTP {status_code})")
    parts.append(str(message))
    return " ".join(parts)


def _print_result(result: dict[str, Any]) -> None:
    summary = result.get("summary") or result.get("quality_summary") or {}
    engine = result.get("engine")

    print("\nپردازش تمام شد.")
    print(f"موتور: {engine}")
    print(f"تعداد زیرنویس‌ها: {len(result.get('segments', []))}")

    language = result.get("language")
    if language:
        probability = result.get("language_probability")
        confidence_text = (
            f" (اطمینان: {probability:.1%})"
            if isinstance(probability, (int, float))
            else ""
        )
        print(f"زبان تشخیص‌داده‌شده: {language}{confidence_text}")
    elif engine == "cloudflare":
        print("زبان تشخیص‌داده‌شده: در پاسخ API گزارش نشده است.")

    # Chunk statistics: Cloudflare keeps them in `summary`, offline keeps
    # per-chunk records in `chunk_reports`.
    if "chunks_total" in summary:
        for key in ("chunks_total", "chunks_processed", "chunks_failed"):
            if key in summary:
                print(f"{key}: {summary[key]}")
    elif "chunk_reports" in result:
        reports = result["chunk_reports"]
        total = len(reports)
        failed = sum(1 for r in reports if r.get("status") == "error")
        print(f"chunks_total: {total}")
        print(f"chunks_processed: {total - failed}")
        print(f"chunks_failed: {failed}")

    # Quality summary is meaningful for offline only.
    if "needs_review" in summary and summary.get("needs_review", 0):
        high_risk = summary.get("high_risk", 0)
        if high_risk > 0:
            print(
                f"نیازمند بازبینی: {summary['needs_review']} "
                f"(پرخطر: {high_risk})"
            )
        else:
            print(f"نیازمند بازبینی: {summary['needs_review']}")

    print(f"\nفایل زیرنویس جدید: {result['output_path']}")
    print("\nزمان اجرای مراحل:")
    for stage, seconds in result.get("performance", {}).items():
        print(f"  {stage}: {seconds:.4f} s")

    errors = result.get("errors", [])
    if errors:
        print(f"\nهشدار: {len(errors)} قطعه با خطا روبه‌رو شده است:")
        for error in errors:
            print(_format_error_line(error))


def _check_config_or_warn() -> None:
    problems = validate_config()
    for problem in problems:
        print(f"هشدار پیکربندی: {problem}", file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    setup_logging()
    logger = get_logger("main.cli")

    parser = _build_parser()
    args = parser.parse_args(argv)

    _check_config_or_warn()

    try:
        # Desktop-first behavior: a plain ``python main.py`` opens the GUI.
        # Keep the CLI available for scripted runs with a video path and for
        # interactive terminal use through the explicit ``--cli`` option.
        if args.gui or (not args.cli and not args.video):
            from gui.interface import run_gui

            run_gui()
            return 0

        video_path = args.video
        if not video_path:
            video_path = input("مسیر فایل ویدیو: ").strip().strip('"')
        if not video_path:
            raise ValueError("مسیر ویدیو وارد نشده است.")

        engine_name = args.engine or _ask_for_engine()
        language = None if args.language == "auto" else args.language

        if engine_name == "cloudflare" and language is not None:
            print(
                "توجه: Cloudflare از انتخاب دستی زبان پشتیبانی نمی‌کند؛ "
                "تشخیص خودکار استفاده می‌شود.",
                file=sys.stderr,
            )
            logger.warning(
                "CLI: language=%r requested for cloudflare; forcing auto-detect.",
                language,
            )
            language = None

        logger.info(
            "CLI invoked: video=%s engine=%s model=%s language=%s",
            Path(video_path).name,
            engine_name,
            args.model,
            language or "auto",
        )

        result = process_video(
            video_path=video_path,
            engine_name=engine_name,
            model_size=args.model,
            language=language,
            initial_prompt=args.prompt,
            chunk_length=args.chunk_length,
            overlap=args.overlap,
            output_dir=args.output_dir,
        )
        _print_result(result)
        return 0

    except KeyboardInterrupt:
        print("\nپردازش توسط کاربر متوقف شد.", file=sys.stderr)
        logger.info("CLI cancelled by KeyboardInterrupt.")
        return 130
    except Exception as exc:
        print(f"\nخطا: {exc.__class__.__name__}: {exc}", file=sys.stderr)
        logger.exception("CLI failed: %s", exc)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())