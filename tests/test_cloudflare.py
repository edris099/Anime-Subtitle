"""Tests for Cloudflare Whisper response parsing and configuration."""

from __future__ import annotations

import pytest
import requests

from engines.cloudflare import (\n    CloudflareEngine,\n    CloudflareTransientError,\n    _parse_timestamp,\n    _parse_vtt,\n    _parse_words,\n)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("1.25", 1.25),
        ("02:03.5", 123.5),
        ("01:02:03.250", 3723.25),
    ],
)
def test_parse_timestamp_accepts_valid_values(value, expected):
    assert _parse_timestamp(value) == expected


@pytest.mark.parametrize(
    "value",
    ["", "00:60", "00:01:60", "01:99:00", "-01", "nan", "inf"],
)
def test_parse_timestamp_rejects_invalid_values(value):
    with pytest.raises(ValueError):
        _parse_timestamp(value)


@pytest.mark.parametrize(
    "timeout",
    [float("nan"), float("inf"), 0, -1, True, "5", (5, float("inf")), (5, 0), (5,), (True, 5)],
)
def test_cloudflare_rejects_invalid_timeouts(timeout):
    with pytest.raises(ValueError):
        CloudflareEngine(timeout=timeout)


def test_cloudflare_accepts_valid_timeout_pair():
    engine = CloudflareEngine(timeout=(3, 12), retry_count=4)
    assert engine.timeout == (3, 12)
    assert engine.retry_count == 4
    engine.close()


@pytest.mark.parametrize("retry_count", [-1, 11, True, 1.5, "5"])
def test_cloudflare_rejects_invalid_retry_count(retry_count):
    with pytest.raises(ValueError):
        CloudflareEngine(retry_count=retry_count)


def test_cloudflare_defaults_to_five_retries():
    engine = CloudflareEngine()
    try:
        assert engine.retry_count == 5
    finally:
        engine.close()


def test_parse_vtt_extracts_timed_cues():
    source = (
        "WEBVTT\n\n"
        "00:00:00.000 --> 00:00:01.200\nHello\n\n"
        "00:00:01.200 --> 00:00:02.500\nworld\n"
    )
    result = _parse_vtt(source)
    assert len(result) == 2
    assert result[0]["text"] == "Hello"
    assert result[0]["start"] == 0
    assert result[1]["end"] == 2.5


def test_parse_vtt_skips_invalid_timestamp_cues():
    source = "WEBVTT\n\n00:00:60.000 --> 00:01:01.000\nBad cue\n"
    assert _parse_vtt(source) == []


def test_parse_words_preserves_word_spacing():
    result = _parse_words([
        {"word": "Hello", "start": 0.0, "end": 0.4},
        {"word": " world", "start": 0.4, "end": 0.9},
    ])
    assert len(result) == 1
    assert result[0]["text"] == "Hello world"


def test_parse_words_discards_invalid_timestamps():
    result = _parse_words([
        {"word": "bad", "start": float("nan"), "end": 1.0},
        {"word": "good", "start": 0.0, "end": 1.0},
    ])
    assert len(result) == 1
    assert result[0]["text"] == "good"



def test_cloudflare_engine_skips_checkpointed_chunks_and_emits_new_checkpoint():
    engine = CloudflareEngine(timeout=(3, 12))
    calls = []
    emitted = []
    progress = []

    saved_segment = {
        "start": 0.2,
        "end": 0.8,
        "text": "saved chunk",
        "chunk_index": 0,
        "chunk_start": 0.0,
        "chunk_end": 5.0,
        "overlap_flags": [],
        "review_reasons": [],
        "review_level": "none",
        "needs_review": False,
        "timing_source": "vtt",
    }
    saved_report = {
        "chunk": 0,
        "language_mode": "auto",
        "language": None,
        "language_probability": None,
        "raw_segment_count": 1,
        "segment_count": 1,
        "status": "success",
    }

    def fake_transcribe_one_chunk(
        path, *, chunk_index, chunk_start, chunk_end, should_cancel=None
    ):
        calls.append((str(path), chunk_index))
        return ([{
            "start": chunk_start + 0.2,
            "end": chunk_start + 0.8,
            "text": "new chunk",
            "chunk_index": chunk_index,
            "chunk_start": chunk_start,
            "chunk_end": chunk_end,
            "overlap_flags": [],
            "review_reasons": [],
            "review_level": "none",
            "needs_review": False,
            "timing_source": "vtt",
        }], 1)

    engine._transcribe_one_chunk = fake_transcribe_one_chunk
    try:
        result = engine.transcribe_chunks(
            [
                {"path": "chunk0.wav", "start": 0.0, "end": 5.0},
                {"path": "chunk1.wav", "start": 5.0, "end": 10.0},
            ],
            completed_chunks=[{
                "index": 0,
                "start": 0.0,
                "end": 5.0,
                "segments": [saved_segment],
                "report": saved_report,
            }],
            on_chunk_result=emitted.append,
            on_chunk_done=lambda: progress.append(True),
        )
    finally:
        engine.close()

    assert calls == [("chunk1.wav", 1)]
    assert [segment["text"] for segment in result["segments"]] == [
        "saved chunk", "new chunk"
    ]
    assert [record["index"] for record in result["completed_chunks"]] == [0, 1]
    assert [record["index"] for record in emitted] == [1]
    assert len(progress) == 2


def test_cloudflare_exhausted_network_retries_raise_transient_error(tmp_path, monkeypatch):
    import engines.cloudflare as cloudflare_module

    class FailingSession:
        def __init__(self):
            self.calls = 0

        def post(self, *_args, **_kwargs):
            self.calls += 1
            raise requests.ConnectionError("offline")

        def close(self):
            pass

    audio = tmp_path / "chunk.wav"
    audio.write_bytes(b"audio")
    session = FailingSession()
    engine = CloudflareEngine(retry_count=2, session=session)
    engine._prepare_credentials = lambda: (
        setattr(engine, "_url", "https://example.invalid"),
        setattr(engine, "_headers", {}),
    )
    monkeypatch.setattr(cloudflare_module, "_sleep_with_cancel", lambda *_args: None)

    try:
        with pytest.raises(CloudflareTransientError):
            engine._send_audio(audio)
    finally:
        engine.close()

    assert session.calls == 3
