"""Utility package with lazy exports to avoid unnecessary optional imports."""

from __future__ import annotations

from importlib import import_module
from typing import Any

_EXPORTS = {
    "cleanup_chunks": ("utils.audio", "cleanup_chunks"),
    "extract_audio": ("utils.audio", "extract_audio"),
    "split_audio": ("utils.audio", "split_audio"),
    "get_log_file_path": ("utils.logger", "get_log_file_path"),
    "get_logger": ("utils.logger", "get_logger"),
    "get_recent_logs": ("utils.logger", "get_recent_logs"),
    "setup_logging": ("utils.logger", "setup_logging"),
    "delete_credentials": ("utils.security", "delete_credentials"),
    "get_credential_source": ("utils.security", "get_credential_source"),
    "get_credentials": ("utils.security", "get_credentials"),
    "has_credentials": ("utils.security", "has_credentials"),
    "save_credentials": ("utils.security", "save_credentials"),
}

__all__ = list(_EXPORTS)


def __getattr__(name: str) -> Any:
    try:
        module_name, attribute = _EXPORTS[name]
    except KeyError:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}") from None
    value = getattr(import_module(module_name), attribute)
    globals()[name] = value
    return value
