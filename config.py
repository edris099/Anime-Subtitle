"""Application configuration.

Central place for paths, model/audio defaults, supported languages, and the
Cloudflare endpoint. Values that users may want to change are read from
environment variables first, then fall back to safe defaults, so both a
``.env`` file and the GUI settings screen work without code edits.
"""

from __future__ import annotations

import math
import os
from pathlib import Path

from dotenv import load_dotenv

# --------------------------------------------------------------------------- #
# Environment
# --------------------------------------------------------------------------- #

BASE_DIR = Path(__file__).resolve().parent
_ENV_PATH = BASE_DIR / ".env"

# Load .env once at import time. Existing environment variables win over the
# file, matching python-dotenv's default behaviour.
if _ENV_PATH.exists():
    load_dotenv(_ENV_PATH, override=False)


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        return float(raw)
    except ValueError:
        return default


# --------------------------------------------------------------------------- #
# Project paths
# --------------------------------------------------------------------------- #

OUTPUT_DIR = BASE_DIR / "outputs"
LOG_DIR = OUTPUT_DIR / "logs"
TEMP_DIR = OUTPUT_DIR / "temp"


# --------------------------------------------------------------------------- #
# Language support
# --------------------------------------------------------------------------- #

SUPPORTED_LANGUAGES: tuple[str, ...] = ("zh", "ja", "en", "fa")

LANGUAGE_LABELS: dict[str, str] = {
    "zh": "Chinese",
    "ja": "Japanese",
    "en": "English",
    "fa": "Persian",
}


# --------------------------------------------------------------------------- #
# Whisper (offline) defaults
# --------------------------------------------------------------------------- #

DEFAULT_MODEL = os.getenv("WHISPER_MODEL", "small")

DEFAULT_LANGUAGE: str | None = None  # None = automatic detection


# --------------------------------------------------------------------------- #
# Audio defaults
# --------------------------------------------------------------------------- #

AUDIO_SAMPLE_RATE = _env_int("AUDIO_SAMPLE_RATE", 16_000)
AUDIO_FORMAT = "wav"

DEFAULT_CHUNK_LENGTH_SECONDS = _env_float("CHUNK_LENGTH_SECONDS", 30.0)
DEFAULT_OVERLAP_SECONDS = _env_float("OVERLAP_SECONDS", 3.0)


# --------------------------------------------------------------------------- #
# Cloudflare settings
# --------------------------------------------------------------------------- #

CLOUDFLARE_API_URL = (
    "https://api.cloudflare.com/client/v4/accounts/"
    "{account_id}/ai/run/@cf/openai/whisper"
)
CLOUDFLARE_CONNECT_TIMEOUT_SECONDS = _env_float("CLOUDFLARE_CONNECT_TIMEOUT_SECONDS", 15.0)
CLOUDFLARE_READ_TIMEOUT_SECONDS = _env_float("CLOUDFLARE_READ_TIMEOUT_SECONDS", 180.0)
CLOUDFLARE_RETRY_COUNT = _env_int("CLOUDFLARE_RETRY_COUNT", 5)

# These are read from the environment (or a .env file) only when no keyring
# entry exists. ``utils.security.get_credentials`` is the canonical accessor.
CLOUDFLARE_ACCOUNT_ID = os.getenv("CLOUDFLARE_ACCOUNT_ID")
CLOUDFLARE_API_TOKEN = os.getenv("CLOUDFLARE_API_TOKEN")


# --------------------------------------------------------------------------- #
# GUI defaults
# --------------------------------------------------------------------------- #

GUI_THEME = os.getenv("GUI_THEME", "dark")
GUI_APPEARANCE = os.getenv("GUI_APPEARANCE", "blue")
GUI_WINDOW_TITLE = "AnimeSubtitle"
GUI_MIN_WIDTH = 900
GUI_MIN_HEIGHT = 640


def validate_config() -> list[str]:
    """Return a list of configuration problems, if any.

    Used by GUI startup to surface misconfiguration early. Empty list
    means the configuration is usable.
    """
    problems: list[str] = []

    if DEFAULT_MODEL not in ("tiny", "base", "small", "medium", "large-v3"):
        problems.append(
            f"Unsupported WHISPER_MODEL '{DEFAULT_MODEL}'. "
            "Use tiny, base, small, medium, or large-v3."
        )

    if AUDIO_SAMPLE_RATE <= 0 or AUDIO_SAMPLE_RATE > 192_000:
        problems.append(
            f"Invalid AUDIO_SAMPLE_RATE: {AUDIO_SAMPLE_RATE}. "
            "Expected 8000–192000 Hz."
        )

    if (
        not math.isfinite(DEFAULT_CHUNK_LENGTH_SECONDS)
        or DEFAULT_CHUNK_LENGTH_SECONDS <= 0
    ):
        problems.append(
            "CHUNK_LENGTH_SECONDS must be finite and positive."
        )
    if (
        not math.isfinite(DEFAULT_OVERLAP_SECONDS)
        or DEFAULT_OVERLAP_SECONDS < 0
    ):
        problems.append(
            "OVERLAP_SECONDS must be finite and non-negative."
        )
    if (
        math.isfinite(DEFAULT_CHUNK_LENGTH_SECONDS)
        and math.isfinite(DEFAULT_OVERLAP_SECONDS)
        and DEFAULT_OVERLAP_SECONDS >= DEFAULT_CHUNK_LENGTH_SECONDS
    ):
        problems.append(
            "OVERLAP_SECONDS must be smaller than CHUNK_LENGTH_SECONDS."
        )

    return problems