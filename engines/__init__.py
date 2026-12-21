"""Transcription engines package with lazy public exports."""

from __future__ import annotations

from typing import Any

__all__ = ["TranscriptionEngine", "CloudflareEngine", "OfflineEngine"]


def __getattr__(name: str) -> Any:
    if name == "TranscriptionEngine":
        from engines.base import TranscriptionEngine
        return TranscriptionEngine
    if name == "CloudflareEngine":
        from engines.cloudflare import CloudflareEngine
        return CloudflareEngine
    if name == "OfflineEngine":
        from engines.offline import OfflineEngine
        return OfflineEngine
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
