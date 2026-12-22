"""Explicit-consent download and local validation for Faster-Whisper models."""

from __future__ import annotations

import json
import shutil
from pathlib import Path


SUPPORTED_MODEL_SIZES = ("tiny", "base", "small", "medium", "large-v3")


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


def _cached_model_path(model_size_or_path: str) -> Path | None:
    """Resolve a model snapshot using local cache only; never download."""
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
    return Path(resolved).expanduser().resolve()


def find_cached_model(model_size_or_path: str) -> Path | None:
    """Return a valid cached model path without accessing the network."""
    if not isinstance(model_size_or_path, str) or not model_size_or_path.strip():
        raise ValueError("model_size_or_path must be a non-empty string.")
    selected = Path(model_size_or_path).expanduser()
    if selected.is_dir():
        return _validate_model_directory(selected)
    resolved = _cached_model_path(model_size_or_path)
    return _validate_model_directory(resolved) if resolved is not None else None


def list_cached_models(
    model_sizes: tuple[str, ...] = SUPPORTED_MODEL_SIZES,
) -> list[dict[str, object]]:
    """Inventory supported model sizes using local cache only.

    Invalid cached snapshots are reported as unhealthy and are never repaired,
    downloaded, or removed by this read-only operation.
    """
    inventory: list[dict[str, object]] = []
    for model_size in model_sizes:
        if not isinstance(model_size, str) or not model_size.strip():
            raise ValueError("model_sizes must contain non-empty strings.")
        path = _cached_model_path(model_size)
        if path is None:
            inventory.append({
                "model_size": model_size,
                "installed": False,
                "healthy": False,
                "path": None,
                "size_bytes": 0,
                "error": None,
            })
            continue

        size_bytes = 0
        try:
            for item in path.rglob("*"):
                if item.is_file():
                    try:
                        size_bytes += item.stat().st_size
                    except OSError:
                        continue
        except OSError:
            pass

        error = None
        try:
            _validate_model_directory(path)
        except Exception as exc:
            error = str(exc)
        inventory.append({
            "model_size": model_size,
            "installed": True,
            "healthy": error is None,
            "path": str(path),
            "size_bytes": size_bytes,
            "error": error,
        })
    return inventory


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


def remove_cached_model(
    model_size: str,
    *,
    active_model_size: str | None = None,
    confirmed: bool = False,
) -> bool:
    """Remove one cached model repository after explicit confirmation.

    The currently selected offline model is protected. Only the exact
    Faster-Whisper repository directory under the Hugging Face hub cache can
    be removed; arbitrary paths and other cache repositories are rejected.
    """
    if not isinstance(model_size, str) or model_size not in SUPPORTED_MODEL_SIZES:
        raise ValueError(f"Unsupported model size: {model_size!r}")
    if not confirmed:
        raise PermissionError("Explicit user confirmation is required to remove a model.")
    if active_model_size == model_size:
        raise PermissionError("The currently selected offline model cannot be removed.")

    snapshot = _cached_model_path(model_size)
    if snapshot is None:
        return False

    try:
        from huggingface_hub.constants import HF_HUB_CACHE
    except Exception as exc:
        raise RuntimeError("The Hugging Face cache location could not be determined.") from exc

    cache_root = Path(HF_HUB_CACHE).expanduser().resolve()
    repository_dir = snapshot.parents[1]
    expected_name = f"models--Systran--faster-whisper-{model_size}"
    if (
        repository_dir.name != expected_name
        or repository_dir.parent != cache_root
        or not repository_dir.is_dir()
    ):
        raise RuntimeError(
            "Refusing to remove the model because its cache path is outside "
            "the expected Faster-Whisper repository."
        )

    shutil.rmtree(repository_dir)
    return True
