"""Heuristic subtitle quality checks and non-destructive duplicate suggestions.

The score is an advisory structural/ASR-signal indicator. It cannot establish
whether recognized words are semantically correct.
"""

from __future__ import annotations

import math
import re
import unicodedata
from collections.abc import Iterable, Mapping
from difflib import SequenceMatcher
from typing import Any

_DEFAULT_TIME_TOLERANCE = 0.45
_DEFAULT_MINIMUM_OVERLAP = 0.55
_DEFAULT_TEXT_SIMILARITY = 0.90
_CONFIDENCE_LOG_PROB_THRESHOLD = -1.0
_NO_SPEECH_PROB_THRESHOLD = 0.60
_COMPRESSION_RATIO_THRESHOLD = 2.4

_SEVERITY_WEIGHT = {"high": 8.0, "medium": 4.0, "low": 1.0}


def _value(segment: Any, key: str, default: Any = None) -> Any:
    if isinstance(segment, Mapping):
        return segment.get(key, default)
    return getattr(segment, key, default)


def _number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return result if math.isfinite(result) else None


def _normalized_text(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value).casefold()
    normalized = normalized.translate(str.maketrans({"ي": "ی", "ك": "ک", "ـ": ""}))
    return "".join(character for character in normalized if character.isalnum())


def _normalized_tokens(value: str) -> list[str]:
    normalized = unicodedata.normalize("NFKC", value).casefold()
    normalized = normalized.translate(str.maketrans({"ي": "ی", "ك": "ک", "ـ": ""}))
    return re.findall(r"[^\W_]+", normalized, flags=re.UNICODE)


def _validate_threshold(name: str, value: Any, *, upper: float | None = None) -> float:
    number = _number(value)
    if number is None or number < 0 or (upper is not None and number > upper):
        boundary = f" between 0 and {upper}" if upper is not None else " and non-negative"
        raise ValueError(f"{name} must be finite{boundary}.")
    return number


def find_duplicate_candidates(
    segments: Iterable[Any],
    *,
    time_tolerance: float = _DEFAULT_TIME_TOLERANCE,
    minimum_overlap: float = _DEFAULT_MINIMUM_OVERLAP,
    text_similarity: float = _DEFAULT_TEXT_SIMILARITY,
) -> list[dict[str, Any]]:
    """Find near-identical cues at nearly the same time without changing them.

    Returned cue indexes are one-based indexes in the supplied sequence. Cues
    that merely repeat at different points in an episode are not duplicates.
    """
    tolerance = _validate_threshold("time_tolerance", time_tolerance)
    overlap_threshold = _validate_threshold(
        "minimum_overlap", minimum_overlap, upper=1.0
    )
    similarity_threshold = _validate_threshold(
        "text_similarity", text_similarity, upper=1.0
    )

    if isinstance(segments, (str, bytes)):
        raise TypeError("segments must be an iterable of subtitle entries.")
    entries: list[dict[str, Any]] = []
    for original_index, segment in enumerate(segments, start=1):
        start = _number(_value(segment, "start"))
        end = _number(_value(segment, "end"))
        text = _value(segment, "text")
        if start is None or end is None or end <= start or not isinstance(text, str):
            continue
        normalized = _normalized_text(text)
        if len(normalized) < 3:
            continue
        entries.append({
            "index": original_index,
            "start": start,
            "end": end,
            "text": text,
            "normalized": normalized,
        })

    entries.sort(key=lambda item: (item["start"], item["end"], item["index"]))
    active: list[dict[str, Any]] = []
    candidates: list[dict[str, Any]] = []

    for current in entries:
        active = [
            previous
            for previous in active
            if previous["end"] >= current["start"] - tolerance
        ]
        for previous in active:
            intersection = max(
                0.0,
                min(previous["end"], current["end"])
                - max(previous["start"], current["start"]),
            )
            shorter_duration = min(
                previous["end"] - previous["start"],
                current["end"] - current["start"],
            )
            overlap_ratio = (
                intersection / shorter_duration if shorter_duration > 0 else 0.0
            )
            close_boundaries = (
                abs(previous["start"] - current["start"]) <= tolerance
                and abs(previous["end"] - current["end"]) <= max(0.75, tolerance * 2)
            )
            if overlap_ratio < overlap_threshold and not close_boundaries:
                continue

            similarity = SequenceMatcher(
                None,
                previous["normalized"],
                current["normalized"],
                autojunk=False,
            ).ratio()
            if similarity < similarity_threshold:
                continue

            previous_quality = (len(previous["normalized"]), len(previous["text"]))
            current_quality = (len(current["normalized"]), len(current["text"]))
            keep_index = (
                previous["index"]
                if previous_quality >= current_quality
                else current["index"]
            )
            remove_index = (
                current["index"] if keep_index == previous["index"] else previous["index"]
            )
            candidates.append({
                "first_index": previous["index"],
                "second_index": current["index"],
                "recommended_keep_index": keep_index,
                "recommended_remove_index": remove_index,
                "similarity": round(similarity, 4),
                "overlap_ratio": round(overlap_ratio, 4),
                "exact_text_match": previous["normalized"] == current["normalized"],
                "start": round(min(previous["start"], current["start"]), 3),
                "end": round(max(previous["end"], current["end"]), 3),
                "message": (
                    f"Cues {previous['index']} and {current['index']} look similar "
                    "and occur at nearly the same time. Compare them before changing either cue."
                ),
            })
        active.append(current)

    return candidates


def analyze_subtitles(
    segments: Iterable[Any],
    *,
    engine_quality: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build an explainable quality summary and advisory issue list."""
    if isinstance(segments, (str, bytes)):
        raise TypeError("segments must be an iterable of subtitle entries.")
    items = list(segments)
    issues: list[dict[str, Any]] = []
    confidence_checked = 0
    penalties: dict[int, float] = {}

    def add_issue(
        code: str,
        severity: str,
        index: int | None,
        message: str,
        *,
        start: float | None = None,
        end: float | None = None,
    ) -> None:
        issue = {
            "code": code,
            "severity": severity,
            "segment_index": index,
            "start": round(start, 3) if start is not None else None,
            "end": round(end, 3) if end is not None else None,
            "message": message,
        }
        issues.append(issue)
        if index is not None and severity in _SEVERITY_WEIGHT:
            penalties[index] = penalties.get(index, 0.0) + _SEVERITY_WEIGHT[severity]

    for index, segment in enumerate(items, start=1):
        start = _number(_value(segment, "start"))
        end = _number(_value(segment, "end"))
        text = _value(segment, "text")
        if not isinstance(text, str) or not text.strip():
            add_issue(
                "empty_text", "high", index, "This cue has no transcript text.",
                start=start, end=end,
            )
            continue
        if start is None or end is None or start < 0 or end <= start:
            add_issue(
                "invalid_timing", "high", index,
                "The cue has an invalid or non-finite time range.",
                start=start, end=end,
            )
            continue

        cleaned = text.strip()
        duration = end - start
        visible_characters = len("".join(cleaned.split()))
        if duration < 0.10:
            add_issue(
                "extremely_short_duration", "low", index,
                "The cue is displayed for less than 0.10 seconds.",
                start=start, end=end,
            )
        elif duration > 12.0:
            add_issue(
                "long_duration", "low", index,
                "The cue remains on screen for more than 12 seconds.",
                start=start, end=end,
            )

        if duration >= 0.5 and visible_characters >= 30:
            characters_per_second = visible_characters / duration
            if characters_per_second > 28.0:
                add_issue(
                    "high_reading_speed", "medium", index,
                    f"The cue contains about {characters_per_second:.1f} characters per second.",
                    start=start, end=end,
                )

        normalized_tokens = _normalized_tokens(cleaned)
        longest_run = 1
        current_run = 1
        for previous, current in zip(normalized_tokens, normalized_tokens[1:]):
            current_run = current_run + 1 if current == previous else 1
            longest_run = max(longest_run, current_run)
        if longest_run >= 5:
            add_issue(
                "repeated_word_run", "medium", index,
                "The same word appears at least five times consecutively.",
                start=start, end=end,
            )

        if re.search(r"[!?.,;:،؛。！？]{4,}", cleaned):
            add_issue(
                "unusual_punctuation_run", "low", index,
                "The cue contains an unusually long punctuation sequence.",
                start=start, end=end,
            )

        if re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", cleaned):
            add_issue(
                "control_character", "high", index,
                "The cue contains a non-printing control character.",
                start=start, end=end,
            )

        metric_flags: list[str] = []
        avg_logprob = _number(_value(segment, "avg_logprob"))
        no_speech_probability = _number(_value(segment, "no_speech_prob"))
        compression_ratio = _number(_value(segment, "compression_ratio"))
        confidence = _number(_value(segment, "confidence"))
        if any(value is not None for value in (
            avg_logprob, no_speech_probability, confidence
        )):
            confidence_checked += 1

        if avg_logprob is not None and avg_logprob < _CONFIDENCE_LOG_PROB_THRESHOLD:
            metric_flags.append("low_asr_log_probability")
            add_issue(
                "low_asr_log_probability", "medium", index,
                f"The engine's average log probability is low ({avg_logprob:.2f}).",
                start=start, end=end,
            )
        if (
            no_speech_probability is not None
            and no_speech_probability > _NO_SPEECH_PROB_THRESHOLD
        ):
            metric_flags.append("high_no_speech_probability")
            add_issue(
                "high_no_speech_probability", "medium", index,
                f"The engine assigned a high no-speech probability ({no_speech_probability:.0%}).",
                start=start, end=end,
            )
        if compression_ratio is not None and compression_ratio > _COMPRESSION_RATIO_THRESHOLD:
            metric_flags.append("high_compression_ratio")
            add_issue(
                "high_compression_ratio", "low", index,
                f"The engine reported a high compression ratio ({compression_ratio:.2f}).",
                start=start, end=end,
            )
        if confidence is not None and confidence < 0.50:
            metric_flags.append("low_confidence")
            add_issue(
                "low_confidence", "medium", index,
                f"The engine confidence is low ({confidence:.0%}).",
                start=start, end=end,
            )

        text_flags = _value(segment, "text_flags", [])
        if isinstance(text_flags, (list, tuple, set)):
            if "long_character_run" in text_flags:
                add_issue(
                    "long_character_run", "medium", index,
                    "The cue contains an unusually long run of the same character.",
                    start=start, end=end,
                )
            if "repeated_phrase" in text_flags:
                add_issue(
                    "repeated_phrase", "medium", index,
                    "The engine detected a repeated phrase in this cue.",
                    start=start, end=end,
                )

        review_levels = {
            str(_value(segment, field, "none")).lower()
            for field in ("review_level", "window_review_level")
        }
        overlap_flags = _value(segment, "overlap_flags", [])
        has_overlap_flag = isinstance(overlap_flags, (list, tuple, set)) and bool(overlap_flags)
        if "high" in review_levels:
            add_issue(
                "engine_high_risk", "high", index,
                "The transcription engine marked this cue or its decoding window as high risk.",
                start=start, end=end,
            )
        elif (
            "medium" in review_levels
            or bool(_value(segment, "needs_review", False))
            or bool(_value(segment, "window_needs_review", False))
            or has_overlap_flag
        ):
            add_issue(
                "engine_review_flag", "medium", index,
                "The transcription engine marked this cue or its decoding window for manual review.",
                start=start, end=end,
            )

    duplicate_candidates = find_duplicate_candidates(items)
    for candidate in duplicate_candidates:
        for index in (candidate["first_index"], candidate["second_index"]):
            segment = items[index - 1]
            add_issue(
                "possible_duplicate", "medium", index,
                (
                    f"Possibly duplicated with cue "
                    f"{candidate['second_index'] if index == candidate['first_index'] else candidate['first_index']}."
                ),
                start=_number(_value(segment, "start")),
                end=_number(_value(segment, "end")),
            )

    total = len(items)
    total_penalty = sum(min(8.0, value) for value in penalties.values())
    score = (
        max(0, min(100, round(100.0 - (100.0 * total_penalty / (8.0 * total)))))
        if total
        else None
    )
    if score is None:
        rating = "not_available"
    elif score >= 90:
        rating = "strong"
    elif score >= 75:
        rating = "good"
    elif score >= 55:
        rating = "review"
    else:
        rating = "weak"

    severity_counts = {
        severity: sum(issue["severity"] == severity for issue in issues)
        for severity in ("high", "medium", "low")
    }
    flagged_indexes = {
        issue["segment_index"]
        for issue in issues
        if issue["segment_index"] is not None
    }
    notes = [
        "This score is a heuristic based on timing, text patterns, and available ASR signals; it does not measure semantic accuracy."
    ]
    if confidence_checked == 0:
        notes.append(
            "Per-cue ASR confidence metrics were not available; the score uses text and timing checks only."
        )
    if duplicate_candidates:
        notes.append(
            "Possible duplicate cues are suggestions only. No cue text or timing was changed."
        )

    report: dict[str, Any] = {
        "score": score,
        "rating": rating,
        "total_segments": total,
        "segments_with_issues": len(flagged_indexes),
        "issue_count": len(issues),
        "issue_counts": severity_counts,
        "duplicate_candidate_count": len(duplicate_candidates),
        "confidence_checked_segments": confidence_checked,
        "confidence_metrics_available": confidence_checked > 0,
        "issues": issues,
        "duplicate_candidates": duplicate_candidates,
        "notes": notes,
    }
    if isinstance(engine_quality, Mapping):
        report["engine_quality_summary"] = dict(engine_quality)
    return report
