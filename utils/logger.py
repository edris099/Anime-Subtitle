"""Lightweight logging setup shared by the CLI and the GUI.

Logs are written to ``outputs/app.log`` (rotating) and, when a GUI is
present, also mirrored to an in-memory buffer the interface can display.
Nothing here ever records Cloudflare credentials or full audio paths beyond
the file name, to keep logs safe to share.
"""

from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from config import OUTPUT_DIR

LOG_DIR = OUTPUT_DIR / "logs"
LOG_FILE = LOG_DIR / "app.log"
LOG_FORMAT = "%(asctime)s | %(levelname)-7s | %(name)s | %(message)s"
LOG_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"

_CONFIGURED = False


class _MemoryBufferHandler(logging.Handler):
    """Keep the most recent log records in memory for the GUI."""

    def __init__(self, capacity: int = 500) -> None:
        super().__init__()
        self.capacity = capacity
        self.records: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        try:
            message = self.format(record)
        except Exception:
            return
        self.records.append(message)
        if len(self.records) > self.capacity:
            del self.records[: len(self.records) - self.capacity]

    def tail(self, count: int = 200) -> list[str]:
        return list(self.records[-count:])


_memory_handler: _MemoryBufferHandler | None = None


def setup_logging(level: int = logging.INFO, *, console: bool = True) -> logging.Logger:
    """Configure the root application logger once.

    Safe to call multiple times; subsequent calls only adjust the level.
    """
    global _CONFIGURED, _memory_handler

    root = logging.getLogger("animesubtitle")
    root.setLevel(level)
    root.propagate = False

    if _CONFIGURED:
        return root

    LOG_DIR.mkdir(parents=True, exist_ok=True)

    formatter = logging.Formatter(LOG_FORMAT, datefmt=LOG_DATE_FORMAT)

    file_handler = RotatingFileHandler(
        LOG_FILE,
        maxBytes=2_000_000,
        backupCount=3,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)
    file_handler.setLevel(logging.DEBUG)
    root.addHandler(file_handler)

    _memory_handler = _MemoryBufferHandler()
    _memory_handler.setFormatter(formatter)
    _memory_handler.setLevel(logging.DEBUG)
    root.addHandler(_memory_handler)

    if console:
        console_handler = logging.StreamHandler(stream=sys.stderr)
        console_handler.setFormatter(formatter)
        console_handler.setLevel(logging.WARNING)
        root.addHandler(console_handler)

    _CONFIGURED = True
    return root


def get_logger(name: str) -> logging.Logger:
    """Return a child logger; ensures logging is configured at least once."""
    if not _CONFIGURED:
        setup_logging()
    return logging.getLogger(f"animesubtitle.{name}")


def get_recent_logs(count: int = 200) -> list[str]:
    """Return the most recent log lines for display in the GUI."""
    if _memory_handler is None:
        return []
    return _memory_handler.tail(count)


def get_log_file_path() -> Path:
    return LOG_FILE