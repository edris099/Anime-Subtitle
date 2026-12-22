"""Background worker for the GUI."""

from __future__ import annotations

import queue
import threading
import traceback
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from core.exceptions import OperationCancelledError
from core.projects import save_resume_checkpoint
from main import process_video
from utils.logger import get_logger

_logger = get_logger("gui.worker")


@dataclass
class WorkerEvent:
    kind: str  # progress, review_required, done, review_declined, error, cancelled
    stage: str = ""
    current: int = 0
    total: int = 0
    message: str = ""
    result: dict[str, Any] | None = None
    error_type: str = ""
    traceback_text: str = ""


@dataclass
class WorkerConfig:
    video_path: str
    engine_name: str = "offline"
    model_size: str = "small"
    device: str = "cpu"
    compute_type: str = "int8"
    language: str | None = None
    initial_prompt: str | None = None
    chunk_length: float = 30.0
    overlap: float = 3.0
    output_dir: str | None = None
    export_formats: tuple[str, ...] = ("srt",)
    audio_stream_index: int | None = None
    project_path: str | None = None
    resume_checkpoint: dict[str, Any] | None = None
    cloudflare_retry_count: int = 5
    cloudflare_connect_timeout: float = 15.0
    cloudflare_read_timeout: float = 180.0


class TranscriptionWorker:
    def __init__(self, config: WorkerConfig) -> None:
        self.config = config
        self._thread: threading.Thread | None = None
        self._cancel_event = threading.Event()
        self._queue: queue.Queue[WorkerEvent] = queue.Queue()
        self._review_response = threading.Event()
        self._review_decision: bool | None = None
        self._started = False

    def start(self) -> None:
        if self._started and self._thread and self._thread.is_alive():
            return
        self._started = True
        self._cancel_event.clear()
        self._thread = threading.Thread(
            target=self._run,
            name="AnimeSubtitleWorker",
            daemon=False,
        )
        self._thread.start()

    def cancel(self) -> None:
        self._cancel_event.set()
        self.respond_to_review(False)

    def respond_to_review(self, approved: bool) -> None:
        """Release the worker after the GUI's pre-export decision."""
        self._review_decision = bool(approved)
        self._review_response.set()

    def _review_before_export(self, result: dict[str, Any]) -> bool:
        self._review_decision = None
        self._review_response.clear()
        self._emit(WorkerEvent(kind="review_required", result=result))
        while not self._review_response.wait(0.1):
            if self._cancel_event.is_set():
                return False
        return bool(self._review_decision)

    def is_running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def is_cancelled(self) -> bool:
        return self._cancel_event.is_set()

    def drain(self) -> list[WorkerEvent]:
        events: list[WorkerEvent] = []
        while True:
            try:
                events.append(self._queue.get_nowait())
            except queue.Empty:
                return events

    def _emit(self, event: WorkerEvent) -> None:
        self._queue.put(event)

    def _progress(self, stage: str, current: int, total: int) -> None:
        self._emit(WorkerEvent(kind="progress", stage=stage, current=current, total=total))

    def _run(self) -> None:
        cfg = self.config
        try:
            _logger.info(
                "Starting transcription: engine=%s model=%s device=%s "
                "compute_type=%s language=%s video=%s",
                cfg.engine_name,
                cfg.model_size,
                cfg.device,
                cfg.compute_type,
                cfg.language or "auto",
                Path(cfg.video_path).name,
            )

            checkpoint_callback = None
            if cfg.project_path:
                checkpoint_callback = lambda payload: save_resume_checkpoint(
                    cfg.project_path, payload
                )

            result = process_video(
                video_path=cfg.video_path,
                engine_name=cfg.engine_name,
                model_size=cfg.model_size,
                device=cfg.device,
                compute_type=cfg.compute_type,
                language=cfg.language,
                initial_prompt=cfg.initial_prompt,
                chunk_length=cfg.chunk_length,
                overlap=cfg.overlap,
                output_dir=cfg.output_dir,
                export_formats=cfg.export_formats,
                audio_stream_index=cfg.audio_stream_index,
                progress_callback=self._progress,
                should_cancel=self._cancel_event.is_set,
                resume_checkpoint=cfg.resume_checkpoint,
                checkpoint_callback=checkpoint_callback,
                review_callback=self._review_before_export,
                project_path=cfg.project_path,
                cloudflare_retry_count=cfg.cloudflare_retry_count,
                cloudflare_connect_timeout=cfg.cloudflare_connect_timeout,
                cloudflare_read_timeout=cfg.cloudflare_read_timeout,
            )

            if self._cancel_event.is_set():
                self._emit(WorkerEvent(
                    kind="cancelled",
                    message="Operation cancelled by the user.",
                ))
                return

            if result.get("export_approved") is False:
                self._emit(WorkerEvent(kind="review_declined", result=result))
                return

            _logger.info(
                "Transcription finished: %d segments → %s",
                len(result.get("segments", [])),
                result.get("output_path"),
            )
            self._emit(WorkerEvent(kind="done", result=result))

        except OperationCancelledError as exc:
            _logger.info("Cancelled: %s", exc)
            self._emit(WorkerEvent(kind="cancelled", message=str(exc)))
        except Exception as exc:  # noqa: BLE001
            tb = traceback.format_exc()
            _logger.error("Transcription failed: %s\n%s", exc, tb)
            self._emit(WorkerEvent(
                kind="error",
                message=str(exc),
                error_type=type(exc).__name__,
                traceback_text=tb,
            ))


@dataclass
class SubtitleExtractionConfig:
    media_path: str
    subtitle_stream_index: int
    ocr_language: str
    output_dir: str | None = None
    project_path: str | None = None


class SubtitleExtractionWorker:
    """Run bitmap subtitle extraction and OCR without blocking the Tk event loop."""

    def __init__(self, config: SubtitleExtractionConfig) -> None:
        self.config = config
        self._thread: threading.Thread | None = None
        self._cancel_event = threading.Event()
        self._queue: queue.Queue[WorkerEvent] = queue.Queue()

    def start(self) -> None:
        if self.is_running():
            return
        self._cancel_event.clear()
        self._thread = threading.Thread(
            target=self._run,
            name="AnimeSubtitleOcrWorker",
            daemon=False,
        )
        self._thread.start()

    def cancel(self) -> None:
        self._cancel_event.set()

    def is_running(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def drain(self) -> list[WorkerEvent]:
        events: list[WorkerEvent] = []
        while True:
            try:
                events.append(self._queue.get_nowait())
            except queue.Empty:
                return events

    def _run(self) -> None:
        from utils.media import extract_pgs_subtitle_track

        cfg = self.config
        try:
            output_path = extract_pgs_subtitle_track(
                cfg.media_path,
                cfg.subtitle_stream_index,
                cfg.ocr_language,
                output_dir=cfg.output_dir,
                should_cancel=self._cancel_event.is_set,
                project_path=cfg.project_path,
            )
            if self._cancel_event.is_set():
                try:
                    Path(output_path).unlink(missing_ok=True)
                except OSError as cleanup_error:
                    _logger.warning(
                        "Could not remove PGS OCR output after cancellation: %s",
                        cleanup_error,
                    )
                self._queue.put(WorkerEvent(
                    kind="cancelled",
                    message="PGS OCR was cancelled by the user.",
                ))
                return
            self._queue.put(WorkerEvent(
                kind="done",
                result={"output_path": str(output_path)},
            ))
        except OperationCancelledError as exc:
            self._queue.put(WorkerEvent(kind="cancelled", message=str(exc)))
        except Exception as exc:  # noqa: BLE001
            self._queue.put(WorkerEvent(
                kind="error",
                message=str(exc),
                error_type=type(exc).__name__,
                traceback_text=traceback.format_exc(),
            ))
