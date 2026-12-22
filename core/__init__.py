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
from core.projects import (
    backup_subtitle_file,
    create_project,
    create_project_backup,
    default_projects_root,
    export_project_zip,
    list_projects,
    open_project,
    save_project_checkpoint,
    search_projects,
    update_project,
)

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
    "backup_subtitle_file",
    "create_project",
    "create_project_backup",
    "default_projects_root",
    "export_project_zip",
    "list_projects",
    "open_project",
    "save_project_checkpoint",
    "search_projects",
    "update_project",
]