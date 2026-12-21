"""Application-wide exception hierarchy.

Every module raises one of these so the GUI and CLI can present consistent,
localized error messages instead of leaking implementation details.
"""


class AnimeSubtitleError(Exception):
    """Base exception for the application."""


class AudioExtractionError(AnimeSubtitleError):
    """Failed to extract audio from the video."""


class AudioChunkingError(AnimeSubtitleError):
    """Failed to split the extracted audio into chunks."""


class TranscriptionError(AnimeSubtitleError):
    """Speech recognition failed."""


class AuthenticationError(TranscriptionError):
    """Cloudflare credentials were rejected."""


class ConfigurationError(AnimeSubtitleError):
    """Application configuration or credentials are missing/invalid."""


class SubtitleExportError(AnimeSubtitleError):
    """Failed to write a subtitle file."""


class OperationCancelledError(AnimeSubtitleError):
    """The user cancelled the operation."""