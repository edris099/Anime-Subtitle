"""Explicit-consent download and local validation for Faster-Whisper models."""

from __future__ import annotations

import json
from pathlib import Path


class ModelNotInstalledError(RuntimeError):
    """Raised when a requested model is not already present in the local cache."""


def _validate_model_directory(model_path: str | Path) -> Path:
    path = Path(model_path).expanduser().resolve()
    if not path.is_dir():
        raise RuntimeError(f"Model directory does not exist: {path}")
    required = ("model.bin", "config.json", "tokenizer.json")
    missing = [
        name for name in required
        if not (path / name).is_file() or (path / name).stat().st_size <= 0
    ]
    if missing:
        raise RuntimeError(
            "The local model is incomplete or damaged; missing/empty files: "
            + ", ".join(missing)
        )
    try:
        config = json.loads((path / "config.json").read_text(encoding="utf-8"))
        tokenizer = json.loads((path / "tokenizer.json").read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise RuntimeError("The local model contains invalid JSON metadata.") from exc
    if not isinstance(config, dict) or not {
        "lang_ids", "suppress_ids", "suppress_ids_begin"
    }.issubset(config):
        raise RuntimeError("The local model config.json is missing required Whisper metadata.")
    if not isinstance(tokenizer, dict):
        raise RuntimeError("The local model tokenizer.json is invalid.")
    return path


def find_cached_model(model_size_or_path: str) -> Path | None:
    """Return a valid cached model path without accessing the network."""
    if not isinstance(model_size_or_path, str) or not model_size_or_path.strip():
        raise ValueError("model_size_or_path must be a non-empty string.")
    selected = Path(model_size_or_path).expanduser()
    if selected.is_dir():
        return _validate_model_directory(selected)
    try:
        from faster_whisper.utils import download_model
    except Exception as exc:
        raise RuntimeError(
            "Faster-Whisper model utilities are unavailable. Install the application dependencies."
        ) from exc
    try:
        resolved = download_model(model_size_or_path.strip(), local_files_only=True)
    except Exception:
        return None
    return _validate_model_directory(resolved)


def download_model_with_consent(model_size: str) -> Path:
    """Download a model. Call only after an explicit user confirmation."""
    if not isinstance(model_size, str) or not model_size.strip():
        raise ValueError("model_size must be a non-empty string.")
    try:
        from faster_whisper.utils import download_model
    except Exception as exc:
        raise RuntimeError(
            "Faster-Whisper model utilities are unavailable. Install the application dependencies."
        ) from exc
    resolved = download_model(model_size.strip(), local_files_only=False)
    return _validate_model_directory(resolved)
