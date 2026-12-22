"""Offline speech-to-text engine powered by Faster-Whisper.

Device and compute type are explicitly selected by the user. The model is
loaded once, with a single worker, and freed by the caller through
``unload_model``/``gc``. Faster-Whisper is imported lazily so users who
only need the Cloudflare engine do not pay the import cost.
"""

from __future__ import annotations

import gc
import math
import re
import unicodedata
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Callable, Iterable

from config import DEFAULT_LANGUAGE, DEFAULT_MODEL, SUPPORTED_LANGUAGES
from core.exceptions import OperationCancelledError, TranscriptionError
from core.models import Segment, TranscriptionResult
from engines.base import TranscriptionEngine
from utils.hardware import validate_device_selection
from utils.model_manager import ModelNotInstalledError, find_cached_model
from utils.logger import get_logger

_logger = get_logger("engines.offline")


# Faster-Whisper decoding settings.
COMPRESSION_RATIO_THRESHOLD = 2.4
LOG_PROB_THRESHOLD = -1.0
NO_SPEECH_THRESHOLD = 0.6
TEMPERATURES = (0.0, 0.2, 0.4)
BEAM_SIZE = 5
VAD_FILTER = False  # Quality over speed; keep False for maximum accuracy.

# Chunk-overlap reconciliation settings.
MIN_OVERLAP_RATIO = 0.50
POSSIBLE_DUPLICATE_SIMILARITY = 0.75
MIN_FUZZY_TEXT_LENGTH = 8
HIGH_TIME_OVERLAP_RATIO = 0.85  # mirrors Cloudflare's threshold

# Do not lock onto an auto-detected language unless confidence is strong.
LANGUAGE_LOCK_THRESHOLD = 0.75


class OfflineEngine(TranscriptionEngine):
    """Offline Faster-Whisper engine with conservative quality checks."""

    def __init__(
        self,
        model_size: str = DEFAULT_MODEL,
        device: str = "cpu",
        compute_type: str = "int8",
    ) -> None:
        if not isinstance(model_size, str) or not model_size.strip():
            raise ValueError("model_size must be a non-empty string.")
        if device not in ("cpu", "cuda"):
            raise ValueError("device must be either 'cpu' or 'cuda'.")
        if not isinstance(compute_type, str) or not compute_type.strip():
            raise ValueError("compute_type must be a non-empty string.")

        self.last_report: dict[str, Any] | None = None
        self.model_size = model_size.strip()
        self.device = device
        self.compute_type = compute_type.strip()
        self.model: Any = None  # faster_whisper.WhisperModel, imported lazily

    # ------------------------------------------------------------------ #
    # Model lifecycle
    # ------------------------------------------------------------------ #

    def load_model(self) -> None:
        """Load the model once, on demand. Safe to call repeatedly."""
        if self.model is None:
            # Validate the explicit selection first. Never silently fall back
            # from CUDA to CPU or change the requested compute type.
            validate_device_selection(self.device, self.compute_type)
            model_path = find_cached_model(self.model_size)
            if model_path is None:
                raise ModelNotInstalledError(
                    f"The selected offline model '{self.model_size}' is not installed. "
                    "Choose Download model in the application and confirm the download, "
                    "or select the online engine."
                )
            from faster_whisper import WhisperModel
            self.model = WhisperModel(
                str(model_path),
                device=self.device,
                compute_type=self.compute_type,
                cpu_threads=0,
                num_workers=1,
                local_files_only=True,
            )

    def unload_model(self) -> None:
        """Release the model and reclaim memory (useful on 8 GB machines)."""
        if self.model is not None:
            del self.model
            self.model = None
            gc.collect()

    # ------------------------------------------------------------------ #
    # Public API — single file
    # ------------------------------------------------------------------ #

    def transcribe(
        self,
        audio_path: Path,
        language: str | None = None,
        should_cancel: Callable[[], bool] | None = None,
    ) -> TranscriptionResult:
        """Transcribe a single audio file; retain diagnostics in ``last_report``."""
        self.last_report = None

        try:
            report = self._transcribe_raw(
                audio_path,
                language=language,
                should_cancel=should_cancel,
            )
            result = TranscriptionResult(
                language=report.get("language") or language or "und",
                segments=tuple(
                    Segment(s["start"], s["end"], s["text"])
                    for s in report["segments"]
                ),
                language_probability=report.get("language_probability"),
            )
        except (
            ValueError,
            TypeError,
            FileNotFoundError,
            OperationCancelledError,
        ):
            # Input and cancellation errors must not be masqueraded as
            # recognition failures.
            raise
        except Exception as exc:
            _logger.error("Offline transcription failed: %s", exc)
            raise TranscriptionError(f"Offline transcription failed: {exc}") from exc

        self.last_report = report
        return result

    # ------------------------------------------------------------------ #
    # Public API — chunked (used by main/GUI)
    # ------------------------------------------------------------------ #

    def transcribe_chunks(
        self,
        chunks: Iterable[dict[str, Any]],
        language: str | None = DEFAULT_LANGUAGE,
        initial_prompt: str | None = None,
        on_chunk_done: Callable[[], None] | None = None,
        should_cancel: Callable[[], bool] | None = None,
        completed_chunks: list[dict[str, Any]] | None = None,
        on_chunk_result: Callable[[dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        """Transcribe or resume chunks, restore timestamps, and reconcile overlaps."""
        self._validate_language(language)
        if initial_prompt is not None and not isinstance(initial_prompt, str):
            raise TypeError("initial_prompt must be a string or None.")
        if initial_prompt == "":
            initial_prompt = None

        if chunks is None:
            raise ValueError("chunks cannot be None.")

        try:
            chunk_iterator = iter(chunks)
        except TypeError as error:
            raise TypeError(
                "chunks must be an iterable of chunk dictionaries."
            ) from error

        chunk_list = list(chunk_iterator)
        if not chunk_list:
            raise ValueError("No audio chunks were provided.")

        completed_by_index: dict[int, dict[str, Any]] = {}
        for checkpoint_record in completed_chunks or []:
            if not isinstance(checkpoint_record, dict):
                continue
            index = checkpoint_record.get("index")
            if isinstance(index, int) and not isinstance(index, bool) and 0 <= index < len(chunk_list):
                completed_by_index[index] = checkpoint_record

        all_segments: list[dict[str, Any]] = []
        errors: list[dict[str, Any]] = []
        chunk_reports: list[dict[str, Any]] = []
        for checkpoint_record in completed_by_index.values():
            saved_segments = checkpoint_record.get("segments")
            saved_report = checkpoint_record.get("report")
            if isinstance(saved_segments, list):
                all_segments.extend(
                    dict(item) for item in saved_segments if isinstance(item, dict)
                )
            if isinstance(saved_report, dict):
                chunk_reports.append(dict(saved_report))

        detected_language: str | None = None
        language_probability: float | None = None
        active_language = language
        saved_language_reports = [
            record["report"]
            for record in completed_by_index.values()
            if isinstance(record.get("report"), dict)
            and record["report"].get("language") in SUPPORTED_LANGUAGES
            and self._safe_float(record["report"].get("language_probability")) is not None
        ]
        if saved_language_reports:
            best_saved_report = max(
                saved_language_reports,
                key=lambda item: self._safe_float(item.get("language_probability")) or 0.0,
            )
            detected_language = best_saved_report.get("language")
            language_probability = self._safe_float(
                best_saved_report.get("language_probability")
            )
            if (
                active_language is None
                and language_probability is not None
                and language_probability >= LANGUAGE_LOCK_THRESHOLD
            ):
                active_language = detected_language

        # ``language_mode`` describes the user's request, not our internal
        # locking. Once we auto-lock, subsequent chunks still run in the
        # "auto" mode from the user's perspective.
        user_requested_language = language
        language_mode = "auto" if user_requested_language is None else "forced"

        _logger.info(
            "Offline transcribe_chunks started: %d chunks (model=%s, mode=%s)",
            len(chunk_list),
            self.model_size,
            language_mode,
        )

        for chunk_index, chunk in enumerate(chunk_list):
            if callable(should_cancel):
                try:
                    if should_cancel():
                        raise OperationCancelledError("Cancelled by user.")
                except OperationCancelledError:
                    raise
                except Exception:
                    pass

            if chunk_index in completed_by_index:
                if callable(on_chunk_done):
                    try:
                        on_chunk_done()
                    except Exception:
                        pass
                continue

            chunk_path: Path | None = None
            try:
                if not isinstance(chunk, dict):
                    raise TypeError("Each chunk must be a dictionary.")

                chunk_path_value = chunk.get("path")
                if chunk_path_value is None:
                    raise ValueError("Chunk is missing its 'path'.")
                chunk_path = Path(chunk_path_value)

                chunk_start = self._safe_float(chunk.get("start"))
                chunk_end = self._safe_float(chunk.get("end"))
                if (
                    chunk_start is None
                    or chunk_end is None
                    or chunk_start < 0
                    or chunk_end <= chunk_start
                ):
                    raise ValueError("Invalid chunk start/end values.")

                language_used = active_language
                result = self._transcribe_raw(
                    chunk_path,
                    language=language_used,
                    initial_prompt=initial_prompt,
                    should_cancel=should_cancel,
                )

                chunk_language = result.get("language")
                chunk_probability = self._safe_float(
                    result.get("language_probability")
                )

                if detected_language is None:
                    detected_language = chunk_language
                    language_probability = chunk_probability
                elif (
                    active_language is None
                    and chunk_language in SUPPORTED_LANGUAGES
                    and chunk_probability is not None
                    and (
                        language_probability is None
                        or chunk_probability > language_probability
                    )
                ):
                    detected_language = chunk_language
                    language_probability = chunk_probability

                has_reliable_text = any(
                    segment.get("text")
                    and not segment.get("needs_review", False)
                    and not segment.get("window_needs_review", False)
                    for segment in result["segments"]
                )
                if (
                    language is None
                    and active_language is None
                    and has_reliable_text
                    and chunk_language in SUPPORTED_LANGUAGES
                    and chunk_probability is not None
                    and chunk_probability >= LANGUAGE_LOCK_THRESHOLD
                ):
                    active_language = chunk_language
                    detected_language = chunk_language
                    language_probability = chunk_probability
                    _logger.info(
                        "Auto-locked language to %s (prob %.2f) at chunk %d.",
                        chunk_language,
                        chunk_probability,
                        chunk_index,
                    )

                chunk_segment_count = len(result["segments"])
                raw_count = result.get("raw_segment_count", 0)
                if chunk_segment_count == 0:
                    _logger.warning(
                        "Chunk %d produced no valid segments after filtering "
                        "(Whisper returned %d raw candidates).",
                        chunk_index,
                        raw_count,
                    )

                success_report = {
                    "chunk": chunk_index,
                    "language_mode": language_mode,
                    "language": chunk_language,
                    "language_probability": chunk_probability,
                    "raw_segment_count": raw_count,
                    "segment_count": chunk_segment_count,
                    "status": "success",
                }
                chunk_reports.append(success_report)

                chunk_segments: list[dict[str, Any]] = []
                for segment_index, segment in enumerate(result["segments"]):
                    segment_record = dict(segment)
                    segment_record["start"] += chunk_start
                    segment_record["end"] += chunk_start
                    segment_record["chunk_index"] = chunk_index
                    segment_record["chunk_start"] = chunk_start
                    segment_record["chunk_end"] = chunk_end

                    seek = segment_record.get("decode_window_seek")
                    segment_record["decode_window_id"] = (
                        f"{chunk_index}:{seek}"
                        if seek is not None
                        else f"{chunk_index}:segment:{segment_index}"
                    )
                    all_segments.append(segment_record)
                    chunk_segments.append(segment_record)

                checkpoint_record = {
                    "index": chunk_index,
                    "start": chunk_start,
                    "end": chunk_end,
                    "segments": chunk_segments,
                    "report": success_report,
                }
                completed_by_index[chunk_index] = checkpoint_record
                if callable(on_chunk_result):
                    try:
                        on_chunk_result(checkpoint_record)
                    except Exception as checkpoint_error:
                        _logger.error(
                            "Could not persist checkpoint for chunk %d: %s",
                            chunk_index,
                            checkpoint_error,
                        )

            except OperationCancelledError:
                raise
            except Exception as error:
                error_record = {
                    "chunk": chunk_index,
                    "path": str(chunk_path) if chunk_path else None,
                    "error_type": type(error).__name__,
                    "error": str(error),
                }
                errors.append(error_record)
                chunk_reports.append({
                    "chunk": chunk_index,
                    "path": str(chunk_path) if chunk_path else None,
                    "language_mode": language_mode,
                    "language": None,
                    "language_probability": None,
                    "raw_segment_count": 0,
                    "segment_count": 0,
                    "status": "error",
                    "error_type": type(error).__name__,
                })
                _logger.warning("Chunk %d failed: %s", chunk_index, error)
            finally:
                if callable(on_chunk_done):
                    try:
                        on_chunk_done()
                    except Exception:
                        pass

        if not all_segments:
            raise RuntimeError(
                f"No subtitles were generated. Chunk errors: {errors}"
            )

        all_segments.sort(key=lambda item: (item["start"], item["end"]))
        all_segments, removed_count, possible_duplicate_pairs = (
            self._deduplicate_chunk_overlaps(all_segments)
        )
        all_segments.sort(key=lambda item: (item["start"], item["end"]))

        review_count = sum(item["needs_review"] for item in all_segments)
        unique_flagged_count = sum(
            1
            for item in all_segments
            if item["needs_review"] or item["window_needs_review"]
        )
        high_risk_count = sum(
            item["review_level"] == "high" for item in all_segments
        )
        decode_window_ids = {item["decode_window_id"] for item in all_segments}
        flagged_decode_windows = {
            item["decode_window_id"]
            for item in all_segments
            if item["window_needs_review"]
        }
        high_risk_decode_windows = {
            item["decode_window_id"]
            for item in all_segments
            if item["window_review_level"] == "high"
        }

        _logger.info(
            "Offline transcribe_chunks done: %d chunks processed, %d failed, "
            "%d segments (%d text-flagged, %d unique-flagged, %d high risk)",
            len(chunk_list) - len(errors),
            len(errors),
            len(all_segments),
            review_count,
            unique_flagged_count,
            high_risk_count,
        )

        return {
            "engine": "offline",
            "language": detected_language,
            "language_probability": language_probability,
            "language_supported": detected_language in SUPPORTED_LANGUAGES,
            "language_locked": active_language is not None,
            "segments": all_segments,
            "review_count": review_count,
            "quality_summary": {
                "total_segments": len(all_segments),
                "needs_review": review_count,
                "segments_with_any_flag": unique_flagged_count,
                "high_risk": high_risk_count,
                "decode_windows": len(decode_window_ids),
                "flagged_decode_windows": len(flagged_decode_windows),
                "high_risk_decode_windows": len(high_risk_decode_windows),
                "exact_overlap_duplicates_removed": removed_count,
                "possible_overlap_duplicates": possible_duplicate_pairs,
            },
            "chunk_reports": chunk_reports,
            "errors": errors,
            "completed_chunks": [
                completed_by_index[index] for index in sorted(completed_by_index)
            ],
        }

    # ------------------------------------------------------------------ #
    # Internals — value safety
    # ------------------------------------------------------------------ #

    @staticmethod
    def _safe_float(value: Any) -> float | None:
        if isinstance(value, bool):
            return None
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            return None
        return number if math.isfinite(number) else None

    @staticmethod
    def _validate_language(language: str | None) -> None:
        if language is not None and language not in SUPPORTED_LANGUAGES:
            supported = ", ".join(sorted(SUPPORTED_LANGUAGES))
            raise ValueError(
                f"Unsupported language '{language}'. Use one of: {supported}."
            )

    @staticmethod
    def normalize_text(text: Any) -> str:
        normalized = unicodedata.normalize("NFKC", str(text)).casefold()
        normalized = normalized.translate(
            str.maketrans({"ي": "ی", "ك": "ک", "ـ": ""})
        )

        characters: list[str] = []
        for character in normalized:
            category = unicodedata.category(character)
            if category in {"Mn", "Me", "Cf"}:
                continue
            if character.isalnum():
                characters.append(character)
            elif character.isspace():
                characters.append(" ")

        return " ".join("".join(characters).split())

    # ------------------------------------------------------------------ #
    # Internals — text heuristics
    # ------------------------------------------------------------------ #

    @classmethod
    def _text_flags(cls, text: str) -> list[str]:
        flags: list[str] = []

        if re.search(r"([\w])\1{5,}", text, flags=re.UNICODE):
            flags.append("long_character_run")

        tokens = cls.normalize_text(text).split()
        longest_run = 1
        current_run = 1

        for previous, current in zip(tokens, tokens[1:]):
            current_run = current_run + 1 if current == previous else 1
            longest_run = max(longest_run, current_run)

        if longest_run >= 5:
            flags.append("long_repeated_word_run")

        max_phrase_size = min(5, len(tokens) // 3)
        for phrase_size in range(2, max_phrase_size + 1):
            phrase_found = False
            last_start = len(tokens) - phrase_size * 3

            for start in range(last_start + 1):
                phrase = tuple(tokens[start : start + phrase_size])
                if len(set(phrase)) == 1:
                    continue

                repetitions = 1
                cursor = start + phrase_size
                while (
                    cursor + phrase_size <= len(tokens)
                    and tuple(tokens[cursor : cursor + phrase_size]) == phrase
                ):
                    repetitions += 1
                    cursor += phrase_size

                if repetitions >= 3:
                    flags.append("repeated_phrase")
                    phrase_found = True
                    break

            if phrase_found:
                break

        return flags

    # ------------------------------------------------------------------ #
    # Internals — quality metrics & review levels
    # ------------------------------------------------------------------ #

    @classmethod
    def _quality_metrics(cls, segment: Any) -> dict[str, Any]:
        avg_logprob = cls._safe_float(getattr(segment, "avg_logprob", None))
        no_speech_prob = cls._safe_float(
            getattr(segment, "no_speech_prob", None)
        )
        compression_ratio = cls._safe_float(
            getattr(segment, "compression_ratio", None)
        )
        temperature = cls._safe_float(getattr(segment, "temperature", None))

        quality_flags: list[str] = []
        if (
            compression_ratio is not None
            and compression_ratio > COMPRESSION_RATIO_THRESHOLD
        ):
            quality_flags.append("high_compression_ratio")
        if avg_logprob is not None and avg_logprob < LOG_PROB_THRESHOLD:
            quality_flags.append("low_avg_logprob")
        if no_speech_prob is not None and no_speech_prob > NO_SPEECH_THRESHOLD:
            quality_flags.append("high_no_speech_probability")

        seek = getattr(segment, "seek", None)
        try:
            decode_window_seek = int(seek) if seek is not None else None
        except (TypeError, ValueError, OverflowError):
            decode_window_seek = None

        # Each quality flag independently contributes a review reason. In
        # particular, ``high_no_speech_probability`` is meaningful on its own
        # (Whisper thinks there was silence yet produced text), so it must
        # not depend on ``low_avg_logprob`` being present too.
        window_review_reasons: list[str] = []
        if "high_compression_ratio" in quality_flags:
            window_review_reasons.append("high_compression_ratio")
        if "low_avg_logprob" in quality_flags:
            window_review_reasons.append("low_avg_logprob")
        if "high_no_speech_probability" in quality_flags:
            window_review_reasons.append("high_no_speech_probability")

        window_review_level = cls._review_level(window_review_reasons)

        return {
            "avg_logprob": avg_logprob,
            "no_speech_prob": no_speech_prob,
            "compression_ratio": compression_ratio,
            "temperature": temperature,
            "decode_window_seek": decode_window_seek,
            "quality_scope": "decode_window",
            "quality_flags": quality_flags,
            "window_review_reasons": window_review_reasons,
            "window_review_level": window_review_level,
            "window_needs_review": window_review_level != "none",
        }

    @staticmethod
    def _review_level(review_reasons: list[str]) -> str:
        reasons = set(review_reasons)
        high_risk_flags = {
            "high_compression_ratio",
            "long_character_run",
            "long_repeated_word_run",
            "repeated_phrase",
        }

        if high_risk_flags.intersection(reasons):
            return "high"
        if {"low_avg_logprob", "high_no_speech_probability"}.issubset(reasons):
            return "high"
        if "low_avg_logprob" in reasons:
            return "medium"
        if "high_no_speech_probability" in reasons:
            return "medium"
        return "medium" if reasons else "none"

    @classmethod
    def _make_record(cls, segment: Any, index: int) -> dict[str, Any] | None:
        raw_text = getattr(segment, "text", None)
        if raw_text is None:
            return None

        text = str(raw_text).strip()
        start = cls._safe_float(getattr(segment, "start", None))
        end = cls._safe_float(getattr(segment, "end", None))

        if (
            not text
            or start is None
            or end is None
            or start < 0
            or end <= start
        ):
            return None

        quality = cls._quality_metrics(segment)
        text_flags = cls._text_flags(text)

        review_reasons = list(text_flags)
        review_level = cls._review_level(review_reasons)

        return {
            "start": start,
            "end": end,
            "text": text,
            "segment_index": index,
            **quality,
            "text_flags": text_flags,
            "overlap_flags": [],
            "review_reasons": review_reasons,
            "review_level": review_level,
            "needs_review": review_level != "none",
        }

    # ------------------------------------------------------------------ #
    # Internals — Faster-Whisper invocation
    # ------------------------------------------------------------------ #

    def _transcribe_raw(
        self,
        audio_path: str | Path,
        language: str | None = DEFAULT_LANGUAGE,
        initial_prompt: str | None = None,
        should_cancel: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        audio_path = Path(audio_path)
        if not audio_path.exists():
            raise FileNotFoundError(f"Audio file not found: {audio_path}")
        if not audio_path.is_file():
            raise ValueError(f"Audio path is not a file: {audio_path}")

        self._validate_language(language)
        if initial_prompt is not None:
            if not isinstance(initial_prompt, str):
                raise TypeError("initial_prompt must be a string or None.")
            if initial_prompt == "":
                initial_prompt = None

        self.load_model()
        assert self.model is not None

        raw_segments, info = self.model.transcribe(
            str(audio_path),
            language=language,
            initial_prompt=initial_prompt,
            beam_size=BEAM_SIZE,
            temperature=TEMPERATURES,
            compression_ratio_threshold=COMPRESSION_RATIO_THRESHOLD,
            log_prob_threshold=LOG_PROB_THRESHOLD,
            no_speech_threshold=NO_SPEECH_THRESHOLD,
            vad_filter=VAD_FILTER,
            condition_on_previous_text=False,
        )

        results: list[dict[str, Any]] = []
        raw_count = 0

        try:
            # Faster-Whisper returns a lazy generator; the actual decoding
            # runs while we iterate. Poll ``should_cancel`` between segments
            # so a long chunk can be interrupted without waiting for the
            # whole decode.
            for index, raw_segment in enumerate(raw_segments):
                if callable(should_cancel):
                    try:
                        if should_cancel():
                            raise OperationCancelledError("Cancelled by user.")
                    except OperationCancelledError:
                        raise
                    except Exception:
                        pass

                raw_count += 1
                record = self._make_record(raw_segment, index)
                if record is not None:
                    results.append(record)
        finally:
            close = getattr(raw_segments, "close", None)
            if callable(close):
                try:
                    close()
                except Exception:
                    pass

        return {
            "language": info.language,
            "language_probability": info.language_probability,
            "segments": results,
            "raw_segment_count": raw_count,
        }

    # ------------------------------------------------------------------ #
    # Internals — chunk-overlap reconciliation
    # ------------------------------------------------------------------ #

    @staticmethod
    def _time_overlap(first: dict[str, Any], second: dict[str, Any]) -> float:
        return max(
            0.0,
            min(first["end"], second["end"])
            - max(first["start"], second["start"]),
        )

    @classmethod
    def _time_overlap_ratio(
        cls, first: dict[str, Any], second: dict[str, Any]
    ) -> float:
        overlap = cls._time_overlap(first, second)
        shorter_duration = min(
            first["end"] - first["start"],
            second["end"] - second["start"],
        )
        return overlap / shorter_duration if shorter_duration > 0 else 0.0

    @classmethod
    def _text_similarity(
        cls, first: dict[str, Any], second: dict[str, Any]
    ) -> float:
        first_text = cls.normalize_text(first["text"])
        second_text = cls.normalize_text(second["text"])
        if not first_text or not second_text:
            return 0.0

        token_similarity = SequenceMatcher(
            None,
            first_text.split(),
            second_text.split(),
            autojunk=False,
        ).ratio()
        character_similarity = SequenceMatcher(
            None,
            first_text.replace(" ", ""),
            second_text.replace(" ", ""),
            autojunk=False,
        ).ratio()
        return max(token_similarity, character_similarity)

    @staticmethod
    def _chunk_context_margin(segment: dict[str, Any]) -> float:
        left_context = max(0.0, segment["start"] - segment["chunk_start"])
        right_context = max(0.0, segment["chunk_end"] - segment["end"])
        return min(left_context, right_context)

    @classmethod
    def _duplicate_context_rank(cls, segment: dict[str, Any]) -> tuple[float, int]:
        return (
            -cls._chunk_context_margin(segment),
            int(segment.get("chunk_index", 0)),
        )

    @staticmethod
    def _mark_possible_duplicate(segment: dict[str, Any]) -> None:
        reason = "possible_overlap_duplicate"
        if reason not in segment["overlap_flags"]:
            segment["overlap_flags"].append(reason)
        if reason not in segment["review_reasons"]:
            segment["review_reasons"].append(reason)
        if segment["review_level"] == "none":
            segment["review_level"] = "medium"
        segment["needs_review"] = True

    @staticmethod
    def _mark_high_time_overlap(segment: dict[str, Any]) -> None:
        reason = "high_time_overlap"
        if reason not in segment["overlap_flags"]:
            segment["overlap_flags"].append(reason)
        review_note = (
            "Strong time overlap across chunks; compare transcripts."
        )
        if review_note not in segment["review_reasons"]:
            segment["review_reasons"].append(review_note)
        if segment["review_level"] == "none":
            segment["review_level"] = "medium"
        segment["needs_review"] = True

    @classmethod
    def _deduplicate_chunk_overlaps(
        cls, segments: list[dict[str, Any]]
    ) -> tuple[list[dict[str, Any]], int, int]:
        kept: list[dict[str, Any]] = []
        removed_count = 0
        possible_duplicate_pairs = 0

        for candidate in segments:
            exact_match_index: int | None = None
            fuzzy_match_indexes: list[int] = []

            for kept_index, previous in enumerate(kept):
                if candidate["chunk_index"] == previous["chunk_index"]:
                    continue

                source_overlap_start = max(
                    candidate["chunk_start"], previous["chunk_start"]
                )
                source_overlap_end = min(
                    candidate["chunk_end"], previous["chunk_end"]
                )
                if source_overlap_end <= source_overlap_start:
                    continue

                shared_start = max(candidate["start"], previous["start"])
                shared_end = min(candidate["end"], previous["end"])
                if shared_end <= shared_start:
                    continue

                shared_audio_overlap = max(
                    0.0,
                    min(shared_end, source_overlap_end)
                    - max(shared_start, source_overlap_start),
                )
                shorter_duration = min(
                    candidate["end"] - candidate["start"],
                    previous["end"] - previous["start"],
                )
                source_overlap_ratio = (
                    shared_audio_overlap / shorter_duration
                    if shorter_duration > 0
                    else 0.0
                )
                if source_overlap_ratio < MIN_OVERLAP_RATIO:
                    continue

                # High time overlap across chunks is worth flagging even when
                # the transcripts differ: it can indicate a duplicate decode
                # of the same speech. Mirrors the Cloudflare behaviour.
                if source_overlap_ratio >= HIGH_TIME_OVERLAP_RATIO:
                    cls._mark_high_time_overlap(candidate)
                    cls._mark_high_time_overlap(previous)

                candidate_text = cls.normalize_text(candidate["text"])
                previous_text = cls.normalize_text(previous["text"])
                if candidate_text and candidate_text == previous_text:
                    exact_match_index = kept_index
                    break

                if min(len(candidate_text), len(previous_text)) >= MIN_FUZZY_TEXT_LENGTH:
                    similarity = cls._text_similarity(candidate, previous)
                    if similarity >= POSSIBLE_DUPLICATE_SIMILARITY:
                        fuzzy_match_indexes.append(kept_index)

            if exact_match_index is not None:
                previous = kept[exact_match_index]
                if cls._duplicate_context_rank(candidate) < cls._duplicate_context_rank(previous):
                    kept[exact_match_index] = candidate
                removed_count += 1
                continue

            for kept_index in fuzzy_match_indexes:
                cls._mark_possible_duplicate(candidate)
                cls._mark_possible_duplicate(kept[kept_index])
                possible_duplicate_pairs += 1

            kept.append(candidate)

        return kept, removed_count, possible_duplicate_pairs