"""Abstract base class every transcription engine must implement."""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Callable, Iterable

from core.models import TranscriptionResult


class TranscriptionEngine(ABC):
    """Common contract for transcription engines.

    Engines expose two entry points:

    * ``transcribe`` — high level, accepts a single audio file and returns a
      ``TranscriptionResult``. Used by tests and simple callers.
    * ``transcribe_chunks`` — chunk-oriented, returns a diagnostic report
      dict. Used by ``main.process_video`` and the GUI so that chunk length,
      overlap, and per-chunk failure handling are uniform across engines.
    """

    @abstractmethod
    def transcribe(
        self,
        audio_path: Path,
        language: str | None = None,
        should_cancel: Callable[[], bool] | None = None,
    ) -> TranscriptionResult:
        """Transcribe audio into timestamped segments."""
        raise NotImplementedError

    @abstractmethod
    def transcribe_chunks(
        self,
        chunks: Iterable[dict[str, Any]],
        language: str | None = None,
        initial_prompt: str | None = None,
        on_chunk_done: Callable[[], None] | None = None,
        should_cancel: Callable[[], bool] | None = None,
        completed_chunks: list[dict[str, Any]] | None = None,
        on_chunk_result: Callable[[dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        """Transcribe pre-split chunks and return a diagnostic report."""
        raise NotImplementedError