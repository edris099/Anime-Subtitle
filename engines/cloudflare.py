"""Cloudflare Workers AI Whisper transcription engine.

Mirrors the public surface of ``engines.offline`` while using Cloudflare's
REST API. Credentials are read from the OS keyring through
``utils.security`` and are never logged or persisted by this module.

The engine consumes pre-split audio chunks (produced by
``utils.audio.split_audio``) so the calling layer controls chunk length and
overlap uniformly for every engine.

Transient failures (timeouts, connection errors, HTTP 5xx) are retried
using the configured retry count (five retries by default) and exponential
backoff. Sleep during retries is cancellable. HTTP 429 and non-transient 4xx
errors propagate immediately.
"""

from __future__ import annotations

import html
import math
import re
import time
import unicodedata
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Callable, Iterable

import requests

from engines.base import TranscriptionEngine
from core.models import Segment, TranscriptionResult
from core.exceptions import OperationCancelledError, TranscriptionError

from config import (
    CLOUDFLARE_API_URL,
    CLOUDFLARE_CONNECT_TIMEOUT_SECONDS,
    CLOUDFLARE_READ_TIMEOUT_SECONDS,
    CLOUDFLARE_RETRY_COUNT,
)
from utils.logger import get_logger
from utils.security import get_credentials

_logger = get_logger("engines.cloudflare")


DEFAULT_TIMEOUT = (CLOUDFLARE_CONNECT_TIMEOUT_SECONDS, CLOUDFLARE_READ_TIMEOUT_SECONDS)
DEFAULT_RETRY_COUNT = CLOUDFLARE_RETRY_COUNT
TRANSIENT_RETRY_DELAYS: tuple[float, ...] = (2.0, 5.0, 10.0, 20.0, 30.0)
MIN_FUZZY_TEXT_LENGTH = 8
POSSIBLE_DUPLICATE_SIMILARITY = 0.75
MIN_OVERLAP_RATIO = 0.50
WORD_TIMING_COVERAGE_ADVANTAGE = 1.10
HIGH_TIME_OVERLAP_RATIO = 0.85

TRANSIENT_HTTP_STATUSES = frozenset({500, 502, 503, 504})
RETRY_SLEEP_POLL_SECONDS = 0.5


class CloudflareError(RuntimeError):
    """Base exception for Cloudflare transcription failures."""


class CloudflareConfigurationError(CloudflareError):
    """Cloudflare credentials or configuration are unavailable."""


class CloudflareAPIError(CloudflareError):
    """Cloudflare rejected or failed a request."""

    def __init__(self, message: str, status_code: int | None = None):
        super().__init__(message)
        self.status_code = status_code


class CloudflareTransientError(CloudflareAPIError):
    """A network/temporary service failure remaining after configured retries."""


class CloudflareAuthenticationError(CloudflareAPIError):
    """Invalid credentials or missing API permissions."""


class CloudflareResponseError(CloudflareError):
    """Cloudflare returned an unusable transcription response."""


_TIMESTAMP = (
    r"(?:\d{1,2}:)?\d{1,2}:\d{2}(?:[.,]\d{1,3})?"
    r"|\d+(?:[.,]\d{1,3})?"
)
_VTT_TIMING_RE = re.compile(
    rf"(?P<start>{_TIMESTAMP})\s+-->\s+(?P<end>{_TIMESTAMP})"
)
_HTML_TAG_RE = re.compile(r"<[^>]*>")
_SENTENCE_END_RE = re.compile(r"[.!?؟。！？…][\"'»’”)]*$")


def _is_cancelled(should_cancel: Callable[[], bool] | None) -> bool:
    if not callable(should_cancel):
        return False
    try:
        return bool(should_cancel())
    except Exception:
        return False


def _sleep_with_cancel(
    delay: float,
    should_cancel: Callable[[], bool] | None,
) -> None:
    """Sleep for ``delay`` seconds, aborting early if cancellation is requested.

    Always performs at least one cancellation check, even when ``delay <= 0``
    (callers rely on this to fail fast before the first request).
    """
    if _is_cancelled(should_cancel):
        raise OperationCancelledError("Cancelled by user.")
    if delay <= 0:
        return
    end = time.monotonic() + delay
    while True:
        remaining = end - time.monotonic()
        if remaining <= 0:
            return
        time.sleep(min(RETRY_SLEEP_POLL_SECONDS, remaining))
        if _is_cancelled(should_cancel):
            raise OperationCancelledError("Cancelled by user.")


def _make_error_entry(
    chunk_index: int,
    exc: BaseException,
    status_code: int | None = None,
    path: str | None = None,
) -> dict[str, Any]:
    return {
        "chunk": chunk_index,
        "path": path,
        "error": str(exc),
        "error_type": type(exc).__name__,
        "status_code": status_code,
    }


def _parse_timestamp(value: str) -> float:
    value = value.strip().replace(",", ".")
    parts = value.split(":")

    try:
        if len(parts) == 1:
            seconds = float(parts[0])
        elif len(parts) == 2:
            minutes = int(parts[0])
            second_part = float(parts[1])
            if minutes < 0 or not 0 <= second_part < 60:
                raise ValueError
            seconds = minutes * 60 + second_part
        elif len(parts) == 3:
            hours = int(parts[0])
            minutes = int(parts[1])
            second_part = float(parts[2])
            if hours < 0 or not 0 <= minutes < 60 or not 0 <= second_part < 60:
                raise ValueError
            seconds = hours * 3600 + minutes * 60 + second_part
        else:
            raise ValueError
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Invalid subtitle timestamp: {value!r}") from exc

    if not math.isfinite(seconds) or seconds < 0:
        raise ValueError(f"Invalid subtitle timestamp: {value!r}")
    return seconds


def _clean_subtitle_text(value: str) -> str:
    value = html.unescape(value)
    value = _HTML_TAG_RE.sub("", value)
    return " ".join(value.split()).strip()


def _is_cjk_text(value: str) -> bool:
    relevant = [char for char in value if not char.isspace()]
    if not relevant:
        return False

    def is_cjk(char: str) -> bool:
        code = ord(char)
        return (
            0x3400 <= code <= 0x4DBF
            or 0x4E00 <= code <= 0x9FFF
            or 0xF900 <= code <= 0xFAFF
            or 0x3040 <= code <= 0x30FF
            or 0xAC00 <= code <= 0xD7AF
        )

    return sum(is_cjk(char) for char in relevant) / len(relevant) >= 0.5


def _join_vtt_lines(lines: list[str]) -> str:
    cleaned = [_clean_subtitle_text(line) for line in lines]
    cleaned = [c for c in cleaned if c]
    if not cleaned:
        return ""
    if len(cleaned) == 1:
        return cleaned[0]

    combined = "".join(cleaned)
    if _is_cjk_text(combined):
        return combined
    return " ".join(cleaned)


def _parse_vtt(vtt_text: str) -> list[dict[str, Any]]:
    if not isinstance(vtt_text, str) or not vtt_text.strip():
        return []

    lines = vtt_text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    segments: list[dict[str, Any]] = []
    index = 0

    while index < len(lines):
        match = _VTT_TIMING_RE.search(lines[index])
        if not match:
            index += 1
            continue

        try:
            start = _parse_timestamp(match.group("start"))
            end = _parse_timestamp(match.group("end"))
        except ValueError:
            index += 1
            continue

        index += 1
        text_lines: list[str] = []
        while index < len(lines) and lines[index].strip():
            if _VTT_TIMING_RE.search(lines[index]):
                break
            text_lines.append(lines[index])
            index += 1

        text = _join_vtt_lines(text_lines)
        if text and end > start:
            segments.append({
                "start": start,
                "end": end,
                "text": text,
                "timing_source": "vtt",
            })

    return segments


def _join_word_pieces(pieces: list[str]) -> str:
    if not pieces:
        return ""

    rest = pieces[1:]
    if rest and all(piece[:1].isspace() for piece in rest):
        return "".join(pieces).strip()

    combined = "".join(pieces)
    if _is_cjk_text(combined):
        return combined.strip()

    return " ".join(piece.strip() for piece in pieces if piece.strip()).strip()


def _parse_words(words: Any) -> list[dict[str, Any]]:
    if not isinstance(words, list):
        return []

    valid_words: list[tuple[float, float, str]] = []
    for item in words:
        if not isinstance(item, dict):
            continue
        word = item.get("word")
        if not isinstance(word, str) or not word.strip():
            continue
        try:
            start = float(item["start"])
            end = float(item["end"])
        except (KeyError, TypeError, ValueError):
            continue
        if not math.isfinite(start) or not math.isfinite(end) or start < 0 or end <= start:
            continue
        valid_words.append((start, end, word))

    valid_words.sort(key=lambda item: (item[0], item[1]))
    if not valid_words:
        return []

    segments: list[dict[str, Any]] = []
    group: list[tuple[float, float, str]] = []

    def flush_group() -> None:
        if not group:
            return
        pieces = [item[2] for item in group]
        text = _join_word_pieces(pieces)
        if text:
            segments.append({
                "start": group[0][0],
                "end": max(item[1] for item in group),
                "text": text,
                "timing_source": "words",
            })
        group.clear()

    for item in valid_words:
        if group:
            previous_end = group[-1][1]
            current_text = _join_word_pieces([entry[2] for entry in group])
            group_duration = item[1] - group[0][0]
            gap = item[0] - previous_end
            should_split = (
                gap > 0.75
                or group_duration > 4.5
                or len(group) >= 8
                or bool(_SENTENCE_END_RE.search(current_text))
            )
            if should_split:
                flush_group()
        group.append(item)

    flush_group()
    return segments


def _covered_duration(segments: list[dict[str, Any]]) -> float:
    intervals: list[tuple[float, float]] = []
    for segment in segments:
        try:
            start = float(segment["start"])
            end = float(segment["end"])
        except (KeyError, TypeError, ValueError):
            continue
        if math.isfinite(start) and math.isfinite(end) and start >= 0 and end > start:
            intervals.append((start, end))

    if not intervals:
        return 0.0

    intervals.sort()
    total = 0.0
    current_start, current_end = intervals[0]

    for start, end in intervals[1:]:
        if start > current_end:
            total += current_end - current_start
            current_start, current_end = start, end
        else:
            current_end = max(current_end, end)

    return total + current_end - current_start


def _normalize_for_comparison(text: str) -> str:
    normalized = unicodedata.normalize("NFKC", text).casefold()
    return "".join(char for char in normalized if char.isalnum())


def _overlap_ratio(first: dict[str, Any], second: dict[str, Any]) -> float:
    intersection = max(
        0.0,
        min(first["end"], second["end"]) - max(first["start"], second["start"]),
    )
    shorter_duration = min(
        first["end"] - first["start"],
        second["end"] - second["start"],
    )
    if shorter_duration <= 0:
        return 0.0
    return intersection / shorter_duration


def _same_source_overlap(first: dict[str, Any], second: dict[str, Any]) -> bool:
    if first.get("chunk_index") == second.get("chunk_index"):
        return False

    source_start = max(first["chunk_start"], second["chunk_start"])
    source_end = min(first["chunk_end"], second["chunk_end"])
    if source_end <= source_start:
        return False

    shared_start = max(first["start"], second["start"])
    shared_end = min(first["end"], second["end"])
    if shared_end <= shared_start:
        return False

    shared_midpoint = (shared_start + shared_end) / 2
    return source_start <= shared_midpoint <= source_end


def _ownership_score(segment: dict[str, Any]) -> float:
    midpoint = (segment["start"] + segment["end"]) / 2
    return max(
        0.0,
        min(midpoint - segment["chunk_start"], segment["chunk_end"] - midpoint),
    )


class CloudflareEngine(TranscriptionEngine):
    """Transcribe audio chunks through Cloudflare Workers AI's Whisper endpoint."""

    def __init__(
        self,
        timeout: int | float | tuple[float, float] = DEFAULT_TIMEOUT,
        retry_count: int = DEFAULT_RETRY_COUNT,
        session: requests.Session | None = None,
    ) -> None:
        raw_timeouts = timeout if isinstance(timeout, tuple) else (timeout,)
        if isinstance(timeout, tuple) and len(raw_timeouts) != 2:
            raise ValueError("timeout tuple must contain connect and read values.")
        if any(
            isinstance(value, bool) or not isinstance(value, (int, float))
            for value in raw_timeouts
        ):
            raise ValueError("timeout values must be numeric, not boolean.")
        timeout_values = tuple(float(value) for value in raw_timeouts)
        if any(
            not math.isfinite(value) or value <= 0
            for value in timeout_values
        ):
            raise ValueError("timeout values must be finite and positive.")

        if (
            isinstance(retry_count, bool)
            or not isinstance(retry_count, int)
            or not 0 <= retry_count <= 10
        ):
            raise ValueError("retry_count must be an integer between 0 and 10.")

        self.last_report: dict[str, Any] | None = None
        self.timeout = timeout
        self.retry_count = retry_count
        self.session = session or requests.Session()
        self._url: str | None = None
        self._headers: dict[str, str] | None = None

    # ------------------------------------------------------------------ #
    # Public API — single file
    # ------------------------------------------------------------------ #

    def transcribe(
        self,
        audio_path: Path,
        language: str | None = None,
        should_cancel: Callable[[], bool] | None = None,
    ) -> TranscriptionResult:
        self.last_report = None
        if language is not None:
            raise ValueError(
                "This Cloudflare adapter supports automatic language "
                "detection only; pass language=None."
            )

        try:
            report = self._transcribe_raw(
                audio_path,
                should_cancel=should_cancel,
            )
            result = TranscriptionResult(
                language=report.get("language") or "und",
                segments=tuple(
                    Segment(s["start"], s["end"], s["text"])
                    for s in report["segments"]
                ),
                language_probability=report.get("language_probability"),
            )
        except (
            CloudflareError,
            TranscriptionError,
            OperationCancelledError,
        ):
            raise
        except Exception as exc:
            _logger.error("Cloudflare transcription failed: %s", exc)
            raise TranscriptionError(f"Cloudflare transcription failed: {exc}") from exc

        self.last_report = report

        if not result.segments:
            errors = report.get("errors") or []
            if errors:
                first = errors[0]
                detail = first.get("error") if isinstance(first, dict) else str(first)
                raise TranscriptionError(
                    f"Cloudflare failed on every chunk: {detail}"
                )
            raise TranscriptionError("Cloudflare returned no subtitle segments.")

        return result

    # ------------------------------------------------------------------ #
    # Public API — chunked (used by main/GUI)
    # ------------------------------------------------------------------ #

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
        if language is not None:
            _logger.warning(
                "Cloudflare engine ignores language=%r; using auto-detection.",
                language,
            )
        if initial_prompt is not None:
            _logger.warning(
                "Cloudflare engine ignores initial_prompt; not supported by the "
                "Cloudflare Whisper endpoint.",
            )

        if chunks is None:
            raise ValueError("chunks cannot be None.")
        if isinstance(chunks, (str, bytes, dict)):
            raise TypeError(
                f"chunks must be an iterable of dicts, not {type(chunks).__name__}."
            )

        try:
            chunk_list = list(chunks)
        except TypeError as error:
            raise TypeError(
                "chunks must be an iterable of chunk dictionaries."
            ) from error

        if not chunk_list:
            raise ValueError("No audio chunks were provided.")

        completed_by_index: dict[int, dict[str, Any]] = {}
        for checkpoint_record in completed_chunks or []:
            if not isinstance(checkpoint_record, dict):
                continue
            checkpoint_index = checkpoint_record.get("index")
            if (
                isinstance(checkpoint_index, int)
                and not isinstance(checkpoint_index, bool)
                and 0 <= checkpoint_index < len(chunk_list)
            ):
                completed_by_index[checkpoint_index] = checkpoint_record

        all_segments: list[dict[str, Any]] = []
        errors: list[dict[str, Any]] = []
        chunk_reports: list[dict[str, Any]] = []
        chunks_processed = len(completed_by_index)
        for checkpoint_record in completed_by_index.values():
            saved_segments = checkpoint_record.get("segments")
            saved_report = checkpoint_record.get("report")
            if isinstance(saved_segments, list):
                all_segments.extend(
                    dict(item) for item in saved_segments if isinstance(item, dict)
                )
            if isinstance(saved_report, dict):
                chunk_reports.append(dict(saved_report))

        _logger.info(
            "Cloudflare transcribe_chunks started: %d chunks", len(chunk_list)
        )

        for index, chunk in enumerate(chunk_list):
            if callable(should_cancel):
                try:
                    if should_cancel():
                        raise OperationCancelledError("Cancelled by user.")
                except OperationCancelledError:
                    raise
                except Exception:
                    pass

            if index in completed_by_index:
                if callable(on_chunk_done):
                    try:
                        on_chunk_done()
                    except Exception:
                        pass
                continue

            chunk_path_str: str | None = None

            try:
                if not isinstance(chunk, dict):
                    raise TypeError("Chunk metadata must be a dictionary.")
                chunk_path = Path(chunk["path"])
                chunk_path_str = str(chunk_path)
                chunk_start = float(chunk["start"])
                chunk_end = float(chunk["end"])
                if not math.isfinite(chunk_start) or not math.isfinite(chunk_end):
                    raise ValueError("Chunk timestamps must be finite numbers.")
                if chunk_start < 0 or chunk_end <= chunk_start:
                    raise ValueError("Chunk timestamps are invalid.")

                chunk_segments, raw_count = self._transcribe_one_chunk(
                    chunk_path,
                    chunk_index=index,
                    chunk_start=chunk_start,
                    chunk_end=chunk_end,
                    should_cancel=should_cancel,
                )
                all_segments.extend(chunk_segments)
                chunks_processed += 1

                success_report = {
                    "chunk": index,
                    "language_mode": "auto",
                    "language": None,
                    "language_probability": None,
                    "raw_segment_count": raw_count,
                    "segment_count": len(chunk_segments),
                    "status": "success",
                }
                chunk_reports.append(success_report)
                checkpoint_record = {
                    "index": index,
                    "start": chunk_start,
                    "end": chunk_end,
                    "segments": [dict(item) for item in chunk_segments],
                    "report": success_report,
                }
                completed_by_index[index] = checkpoint_record
                if callable(on_chunk_result):
                    try:
                        on_chunk_result(checkpoint_record)
                    except Exception as checkpoint_error:
                        _logger.error(
                            "Could not persist checkpoint for chunk %d: %s",
                            index,
                            checkpoint_error,
                        )

            except OperationCancelledError:
                raise
            except (CloudflareConfigurationError, CloudflareAuthenticationError) as exc:
                _logger.error("Cloudflare auth/config failed: %s", exc)
                raise
            except CloudflareTransientError:
                # Abort so the orchestrator can switch to a compatible local model.
                raise
            except CloudflareAPIError as exc:
                if exc.status_code == 429:
                    _logger.warning("Cloudflare rate limited (429); aborting.")
                    raise
                _logger.warning(
                    "Chunk %d failed (HTTP %s): %s",
                    index,
                    exc.status_code,
                    exc,
                )
                errors.append(
                    _make_error_entry(index, exc, exc.status_code, chunk_path_str)
                )
                chunk_reports.append({
                    "chunk": index,
                    "path": chunk_path_str,
                    "language_mode": "auto",
                    "language": None,
                    "language_probability": None,
                    "raw_segment_count": 0,
                    "segment_count": 0,
                    "status": "error",
                    "error_type": type(exc).__name__,
                })
            except Exception as exc:
                _logger.warning("Chunk %d failed: %s", index, exc)
                errors.append(_make_error_entry(index, exc, path=chunk_path_str))
                chunk_reports.append({
                    "chunk": index,
                    "path": chunk_path_str,
                    "language_mode": "auto",
                    "language": None,
                    "language_probability": None,
                    "raw_segment_count": 0,
                    "segment_count": 0,
                    "status": "error",
                    "error_type": type(exc).__name__,
                })
            finally:
                if callable(on_chunk_done):
                    try:
                        on_chunk_done()
                    except Exception:
                        pass

        deduplicated, removed_count, possible_count = self._deduplicate_chunk_overlaps(
            all_segments
        )

        summary = {
            "provider": "cloudflare",
            "chunks_total": len(chunk_list),
            "chunks_processed": chunks_processed,
            "chunks_failed": len(errors),
            "segments_total": len(deduplicated),
            "exact_overlap_duplicates_removed": removed_count,
            "possible_overlap_duplicate_pairs": possible_count,
        }

        _logger.info(
            "Cloudflare transcribe_chunks done: %d ok, %d failed, %d segments",
            chunks_processed,
            len(errors),
            len(deduplicated),
        )

        return {
            "provider": "cloudflare",
            "engine": "cloudflare",
            "language": None,
            "language_probability": None,
            "language_supported": False,
            "language_locked": False,
            "segments": deduplicated,
            "chunk_reports": chunk_reports,
            "errors": errors,
            "completed_chunks": [
                completed_by_index[index] for index in sorted(completed_by_index)
            ],
            "summary": summary,
        }

    # ------------------------------------------------------------------ #
    # Internals — credentials
    # ------------------------------------------------------------------ #

    def _prepare_credentials(self) -> None:
        if self._url and self._headers:
            return

        try:
            account_id, api_token = get_credentials()
        except Exception as exc:
            raise CloudflareConfigurationError(
                "Could not read Cloudflare credentials from the system keyring."
            ) from exc

        if not isinstance(account_id, str) or not account_id.strip():
            raise CloudflareConfigurationError(
                "Cloudflare Account ID is missing. Save it in the application "
                "settings first."
            )
        if not isinstance(api_token, str) or not api_token.strip():
            raise CloudflareConfigurationError(
                "Cloudflare API Token is missing. Save it in the application "
                "settings first."
            )
        if not isinstance(CLOUDFLARE_API_URL, str) or "{account_id}" not in CLOUDFLARE_API_URL:
            raise CloudflareConfigurationError(
                "CLOUDFLARE_API_URL is missing or incorrectly configured in config.py."
            )

        self._url = CLOUDFLARE_API_URL.format(account_id=account_id.strip())
        self._headers = {
            "Authorization": f"Bearer {api_token.strip()}",
            "Content-Type": "application/octet-stream",
            "Accept": "application/json",
        }

    @staticmethod
    def _format_api_errors(payload: Any, status_code: int | None = None) -> str:
        messages: list[str] = []
        if isinstance(payload, dict):
            errors = payload.get("errors", [])
            if isinstance(errors, list):
                for error in errors:
                    if isinstance(error, dict):
                        message = error.get("message")
                        code = error.get("code")
                        if message:
                            messages.append(
                                f"{message} (code: {code})"
                                if code is not None
                                else str(message)
                            )

        details = "; ".join(messages) if messages else "No error details were returned."
        prefix = (
            f"Cloudflare API request failed (HTTP {status_code}). "
            if status_code
            else "Cloudflare API request failed. "
        )
        return prefix + details

    # ------------------------------------------------------------------ #
    # Internals — HTTP with transient retry
    # ------------------------------------------------------------------ #

    def _post_once(self, path: Path) -> requests.Response:
        assert self._url is not None and self._headers is not None
        with path.open("rb") as audio_file:
            return self.session.post(
                self._url,
                headers=self._headers,
                data=audio_file,
                timeout=self.timeout,
            )

    def _send_audio(
        self,
        audio_path: Path,
        should_cancel: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        path = Path(audio_path).expanduser()
        if not path.exists():
            raise FileNotFoundError(f"Audio file not found: {path}")
        if not path.is_file():
            raise ValueError(f"Audio path is not a file: {path}")
        if path.stat().st_size <= 0:
            raise ValueError(f"Audio file is empty: {path}")

        self._prepare_credentials()

        attempts = [0.0] + [
            TRANSIENT_RETRY_DELAYS[min(index, len(TRANSIENT_RETRY_DELAYS) - 1)]
            for index in range(self.retry_count)
        ]
        response: requests.Response | None = None
        last_network_error: Exception | None = None

        for attempt_index, delay in enumerate(attempts):
            if delay > 0:
                _logger.info(
                    "Waiting %.1fs before retry attempt %d/%d",
                    delay,
                    attempt_index + 1,
                    len(attempts),
                )
            # Always call the sleep helper: it performs the cancellation
            # check at entry even when delay == 0, so the first attempt is
            # guarded without a separate check here.
            _sleep_with_cancel(delay, should_cancel)

            try:
                response = self._post_once(path)
            except requests.Timeout as exc:
                last_network_error = exc
                if attempt_index < len(attempts) - 1:
                    _logger.warning(
                        "Cloudflare timeout on attempt %d/%d",
                        attempt_index + 1,
                        len(attempts),
                    )
                    continue
                raise CloudflareTransientError(
                    "Cloudflare request timed out after configured retries. "
                    "The connection may be unavailable."
                ) from exc
            except requests.RequestException as exc:
                last_network_error = exc
                if attempt_index < len(attempts) - 1:
                    _logger.warning(
                        "Cloudflare connection error on attempt %d/%d (%s)",
                        attempt_index + 1,
                        len(attempts),
                        exc.__class__.__name__,
                    )
                    continue
                raise CloudflareTransientError(
                    f"Could not connect to Cloudflare after configured retries: "
                    f"{exc.__class__.__name__}."
                ) from exc

            if (
                response.status_code in TRANSIENT_HTTP_STATUSES
                and attempt_index < len(attempts) - 1
            ):
                _logger.warning(
                    "Transient HTTP %s on attempt %d/%d",
                    response.status_code,
                    attempt_index + 1,
                    len(attempts),
                )
                response = None
                continue

            break

        if response is None:
            if isinstance(last_network_error, Exception):
                raise CloudflareTransientError(
                    f"Could not connect to Cloudflare after configured retries: "
                    f"{last_network_error.__class__.__name__}."
                ) from last_network_error
            raise CloudflareTransientError("Cloudflare request failed after configured retries.")

        try:
            payload = response.json()
        except ValueError as exc:
            raise CloudflareResponseError(
                f"Cloudflare returned a non-JSON response (HTTP {response.status_code})."
            ) from exc

        if not response.ok:
            message = self._format_api_errors(payload, response.status_code)
            if response.status_code in (401, 403):
                raise CloudflareAuthenticationError(message, response.status_code)
            if response.status_code in TRANSIENT_HTTP_STATUSES:
                raise CloudflareTransientError(message, response.status_code)
            raise CloudflareAPIError(message, response.status_code)

        if not isinstance(payload, dict):
            raise CloudflareResponseError("Cloudflare returned an unexpected response format.")

        if payload.get("success") is False:
            raise CloudflareAPIError(self._format_api_errors(payload))

        result = payload.get("result", payload)
        if not isinstance(result, dict):
            raise CloudflareResponseError(
                "Cloudflare response does not contain a valid result object."
            )

        text = result.get("text")
        if not isinstance(text, str) or not text.strip():
            raise CloudflareResponseError("Cloudflare returned no transcription text.")

        return result

    # ------------------------------------------------------------------ #
    # Internals — per-chunk conversion
    # ------------------------------------------------------------------ #

    def _transcribe_one_chunk(
        self,
        audio_path: Path,
        *,
        chunk_index: int,
        chunk_start: float,
        chunk_end: float,
        should_cancel: Callable[[], bool] | None = None,
    ) -> tuple[list[dict[str, Any]], int]:
        """Transcribe one chunk.

        Returns ``(converted_segments, raw_segment_count)``. ``raw_segment_count``
        is the number of cues produced by the VTT/word parser *before*
        conversion filtering; a lower ``len(converted_segments)`` means some
        cues were dropped (out-of-range timestamps, sub-millisecond rounding,
        etc.). This mirrors ``OfflineEngine``'s semantics.
        """
        result = self._send_audio(audio_path, should_cancel=should_cancel)

        vtt_segments = _parse_vtt(result.get("vtt", ""))
        word_segments = _parse_words(result.get("words"))

        if not vtt_segments:
            segments = word_segments
        elif not word_segments:
            segments = vtt_segments
        else:
            vtt_coverage = _covered_duration(vtt_segments)
            word_coverage = _covered_duration(word_segments)
            segments = (
                word_segments
                if word_coverage > vtt_coverage * WORD_TIMING_COVERAGE_ADVANTAGE
                else vtt_segments
            )

        raw_count = len(segments)

        if not segments:
            raise CloudflareResponseError(
                "The API returned transcription text but no usable VTT or word timestamps."
            )

        converted: list[dict[str, Any]] = []
        chunk_duration = max(0.0, chunk_end - chunk_start)

        for segment in segments:
            local_start = max(0.0, float(segment["start"]))
            local_end = min(float(segment["end"]), chunk_duration)
            if local_end <= local_start:
                continue

            start_r = round(chunk_start + local_start, 3)
            end_r = round(chunk_start + local_end, 3)
            if end_r <= start_r:
                continue

            converted.append({
                "start": start_r,
                "end": end_r,
                "text": segment["text"],
                "chunk_index": chunk_index,
                "chunk_start": chunk_start,
                "chunk_end": chunk_end,
                "timing_source": segment.get("timing_source", "unknown"),
                "overlap_flags": [],
                "review_reasons": [],
                "review_level": "none",
                "needs_review": False,
            })

        if not converted:
            raise CloudflareResponseError(
                "Cloudflare returned no valid timed subtitle segments."
            )
        return converted, raw_count

    # ------------------------------------------------------------------ #
    # Internals — overlap deduplication
    # ------------------------------------------------------------------ #

    @staticmethod
    def _mark_high_time_overlap(segment: dict[str, Any]) -> None:
        reason = "high_time_overlap"
        if reason not in segment["overlap_flags"]:
            segment["overlap_flags"].append(reason)
        review_note = "Strong time overlap across chunks; compare transcripts."
        if review_note not in segment["review_reasons"]:
            segment["review_reasons"].append(review_note)
        if segment.get("review_level", "none") == "none":
            segment["review_level"] = "medium"
        segment["needs_review"] = True

    @staticmethod
    def _mark_possible_duplicate(segment: dict[str, Any]) -> None:
        reason = "possible_overlap_duplicate"
        if reason not in segment["overlap_flags"]:
            segment["overlap_flags"].append(reason)
        review_note = "Similar text appears in overlapping audio chunks."
        if review_note not in segment["review_reasons"]:
            segment["review_reasons"].append(review_note)
        if segment.get("review_level", "none") == "none":
            segment["review_level"] = "medium"
        segment["needs_review"] = True

    @staticmethod
    def _deduplicate_chunk_overlaps(
        segments: list[dict[str, Any]],
    ) -> tuple[list[dict[str, Any]], int, int]:
        ordered = sorted(segments, key=lambda item: (item["start"], item["end"]))
        kept: list[dict[str, Any]] = []
        removed_count = 0
        possible_duplicate_pairs = 0

        for candidate in ordered:
            candidate_text = _normalize_for_comparison(candidate["text"])

            exact_index: int | None = None
            high_overlap_matches: list[dict[str, Any]] = []
            fuzzy_matches: list[dict[str, Any]] = []

            for kept_index, existing in enumerate(kept):
                if not _same_source_overlap(candidate, existing):
                    continue

                ratio = _overlap_ratio(candidate, existing)
                if ratio < MIN_OVERLAP_RATIO:
                    continue

                existing_text = _normalize_for_comparison(existing["text"])
                if not candidate_text or not existing_text:
                    continue

                if candidate_text == existing_text:
                    exact_index = kept_index
                    break

                if ratio >= HIGH_TIME_OVERLAP_RATIO:
                    high_overlap_matches.append(existing)

                if min(len(candidate_text), len(existing_text)) >= MIN_FUZZY_TEXT_LENGTH:
                    similarity = SequenceMatcher(
                        None, candidate_text, existing_text
                    ).ratio()
                    if similarity >= POSSIBLE_DUPLICATE_SIMILARITY:
                        fuzzy_matches.append(existing)

            if exact_index is not None:
                existing = kept[exact_index]
                if _ownership_score(candidate) > _ownership_score(existing):
                    kept[exact_index] = candidate
                removed_count += 1
                continue

            for existing in high_overlap_matches:
                CloudflareEngine._mark_high_time_overlap(existing)
                CloudflareEngine._mark_high_time_overlap(candidate)

            for existing in fuzzy_matches:
                CloudflareEngine._mark_possible_duplicate(existing)
                CloudflareEngine._mark_possible_duplicate(candidate)
                possible_duplicate_pairs += 1

            kept.append(candidate)

        kept.sort(key=lambda item: (item["start"], item["end"]))
        return kept, removed_count, possible_duplicate_pairs

    # ------------------------------------------------------------------ #
    # Internals — direct-file path with cleanup
    # ------------------------------------------------------------------ #

    def _transcribe_raw(
        self,
        audio_path: str | Path,
        chunk_length: float = 30,
        overlap: float = 3,
        should_cancel: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        from utils.audio import cleanup_chunks, split_audio

        path = Path(audio_path).expanduser()
        if not path.exists():
            raise FileNotFoundError(f"Audio file not found: {path}")
        if not path.is_file():
            raise ValueError(f"Audio path is not a file: {path}")

        chunks = split_audio(
            path,
            chunk_length=chunk_length,
            overlap=overlap,
            should_cancel=should_cancel,
        )
        try:
            return self.transcribe_chunks(
                chunks,
                should_cancel=should_cancel,
            )
        finally:
            cleanup_chunks(chunks)

    def check_connection(self) -> dict[str, Any]:
        """Probe the configured inference endpoint without sending user media.

        An empty request body exercises DNS/TLS, account routing, token
        authorization, and endpoint availability. HTTP 400 is the expected
        response for an empty audio payload and confirms the endpoint was
        reached and accepted the request far enough to validate its input.
        """
        self._prepare_credentials()
        started = time.perf_counter()
        try:
            response = self.session.post(
                self._url,
                headers=self._headers,
                data=b"",
                timeout=self.timeout,
            )
        except requests.Timeout as exc:
            raise CloudflareTransientError(
                "Cloudflare connection test timed out. Check the network and timeout settings."
            ) from exc
        except requests.RequestException as exc:
            raise CloudflareTransientError(
                "Could not reach Cloudflare during the connection test: "
                f"{exc.__class__.__name__}."
            ) from exc

        elapsed_ms = round((time.perf_counter() - started) * 1000)
        status = int(response.status_code)
        try:
            payload = response.json()
        except (TypeError, ValueError):
            payload = {}

        if status in (401, 403):
            raise CloudflareAuthenticationError(
                self._format_api_errors(payload, status), status
            )
        if status in TRANSIENT_HTTP_STATUSES:
            raise CloudflareTransientError(
                self._format_api_errors(payload, status), status
            )
        if status == 429:
            return {
                "connected": True,
                "ready": False,
                "status_code": status,
                "latency_ms": elapsed_ms,
                "message": "Cloudflare is reachable, but the API is rate-limiting requests.",
            }
        if status == 400:
            detail = self._format_api_errors(payload, status)
            expected_empty_payload_error = any(
                marker in detail.casefold()
                for marker in ("audio", "empty", "payload", "input")
            )
            return {
                "connected": True,
                "ready": expected_empty_payload_error,
                "status_code": status,
                "latency_ms": elapsed_ms,
                "message": (
                    "Cloudflare endpoint reached and credentials accepted. "
                    "The HTTP 400 response is expected for the empty test payload; "
                    "no user audio was uploaded."
                    if expected_empty_payload_error
                    else "Cloudflare responded, but the endpoint returned an unexpected "
                    f"HTTP 400 response: {detail}"
                ),
            }
        if not response.ok:
            raise CloudflareAPIError(
                self._format_api_errors(payload, status), status
            )
        if isinstance(payload, dict) and payload.get("success") is False:
            raise CloudflareAPIError(
                self._format_api_errors(payload, status), status
            )
        return {
            "connected": True,
            "ready": True,
            "status_code": status,
            "latency_ms": elapsed_ms,
            "message": (
                "Cloudflare endpoint responded successfully. "
                "No user audio was uploaded."
            ),
        }

    def close(self) -> None:
        self.session.close()

    def __enter__(self) -> "CloudflareEngine":
        return self

    def __exit__(self, exc_type: Any, exc_value: Any, traceback: Any) -> None:
        self.close()