"""Reusable transcription pipeline for processing pre-split audio chunks."""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from typing import Any

from core.exceptions import OperationCancelledError, TranscriptionError
from core.models import Segment
from engines.base import TranscriptionEngine


class TranscriptionPipeline:
    """Validate and normalize the output of a transcription engine.

    Audio extraction and chunk creation remain in the application entry point.
    This class owns the engine boundary: cancellation checks, engine invocation,
    and normalization of the returned segment report.
    """

    def __init__(self, engine: TranscriptionEngine) -> None:
        if not callable(getattr(engine, "transcribe_chunks", None)):
            raise TypeError("engine must provide transcribe_chunks().")
        self.engine = engine

    @staticmethod
    def _check_cancelled(
        should_cancel: Callable[[], bool] | None,
    ) -> None:
        if not callable(should_cancel):
            return
        try:
            cancelled = bool(should_cancel())
        except Exception:
            # A faulty UI callback must not interrupt a transcription.
            cancelled = False
        if cancelled:
            raise OperationCancelledError("Cancelled by user.")

    @staticmethod
    def _normalize_segments(raw_segments: Any) -> list[dict[str, Any]]:
        if raw_segments is None:
            return []
        if not isinstance(raw_segments, (list, tuple)):
            raise TranscriptionError(
                "The transcription engine returned segments in an invalid format."
            )

        normalized: list[dict[str, Any]] = []
        for index, raw in enumerate(raw_segments, start=1):
            if not isinstance(raw, Mapping):
                raise TranscriptionError(
                    f"Transcription segment {index} is not a mapping."
                )

            try:
                start = raw["start"]
                end = raw["end"]
                text = raw["text"]

                if isinstance(start, bool) or isinstance(end, bool):
                    raise ValueError("Boolean timestamps are not valid.")

                start_value = float(start)
                end_value = float(end)

                if not isinstance(text, str):
                    raise ValueError("Segment text must be a string.")

                segment = Segment(
                    start=start_value,
                    end=end_value,
                    text=text.strip(),
                )
            except (KeyError, TypeError, ValueError, OverflowError) as exc:
                raise TranscriptionError(
                    f"Transcription segment {index} has invalid data: {exc}"
                ) from exc

            item = dict(raw)
            item["start"] = segment.start
            item["end"] = segment.end
            item["text"] = segment.text
            normalized.append(item)

        normalized.sort(key=lambda item: (item["start"], item["end"]))
        return normalized

    def run(
        self,
        chunks: Any,
        language: str | None = None,
        initial_prompt: str | None = None,
        on_chunk_done: Callable[[], None] | None = None,
        should_cancel: Callable[[], bool] | None = None,
        completed_chunks: list[dict[str, Any]] | None = None,
        on_chunk_result: Callable[[dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        """Transcribe chunks and return a normalized diagnostic report."""
        self._check_cancelled(should_cancel)

        engine_kwargs: dict[str, Any] = {
            "language": language,
            "initial_prompt": initial_prompt,
            "on_chunk_done": on_chunk_done,
            "should_cancel": should_cancel,
        }
        if completed_chunks is not None:
            engine_kwargs["completed_chunks"] = completed_chunks
        if on_chunk_result is not None:
            engine_kwargs["on_chunk_result"] = on_chunk_result

        report = self.engine.transcribe_chunks(chunks, **engine_kwargs)

        self._check_cancelled(should_cancel)

        if not isinstance(report, Mapping):
            raise TranscriptionError(
                "The transcription engine returned an invalid report."
            )

        result = dict(report)
        engine_segments = result.get("segments", [])
        if isinstance(engine_segments, (list, tuple)):
            # Keep the original engine transcript for TXT export and auditing.
            result["raw_segments"] = [
                dict(item) if isinstance(item, Mapping) else item
                for item in engine_segments
            ]
        result["segments"] = self._normalize_segments(engine_segments)
        return result
