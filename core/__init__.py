"""Core package: models, exceptions, and the processing pipeline."""

from core.exceptions import (
    AnimeSubtitleError,
    AudioChunkingError,
    AudioExtractionError,
    AuthenticationError,
    ConfigurationError,
    OperationCancelledError,
    SubtitleExportError,
    TranscriptionError,
)
from core.models import Segment, SubtitleDocument, TranscriptionResult

__all__ = [
    "AnimeSubtitleError",
    "AudioChunkingError",
    "AudioExtractionError",
    "AuthenticationError",
    "ConfigurationError",
    "OperationCancelledError",
    "SubtitleExportError",
    "TranscriptionError",
    "Segment",
    "SubtitleDocument",
    "TranscriptionResult",
]