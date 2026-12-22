"""Tests for offline-engine text normalization and diagnostics."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from engines.offline import OfflineEngine
from utils.model_manager import ModelNotInstalledError


def test_normalize_text_maps_arabic_yeh_and_kaf_for_persian():
    assert OfflineEngine.normalize_text("ي ك") == "ی ک"


def test_text_flags_detect_long_repeated_word_runs():
    flags = OfflineEngine._text_flags("echo echo echo echo echo")
    assert "long_repeated_word_run" in flags


def test_make_record_keeps_valid_transcript_text():
    raw = SimpleNamespace(
        start=0.25,
        end=1.5,
        text="A valid spoken sentence.",
        avg_logprob=-0.2,
        no_speech_prob=0.1,
        compression_ratio=1.2,
        temperature=0.0,
        seek=0,
    )
    record = OfflineEngine._make_record(raw, 3)
    assert record is not None
    assert record["start"] == 0.25
    assert record["end"] == 1.5
    assert record["text"] == "A valid spoken sentence."
    assert record["segment_index"] == 3
    assert record["needs_review"] is False


def test_make_record_rejects_non_finite_timestamp():
    raw = SimpleNamespace(start=float("nan"), end=1.5, text="Invalid")
    assert OfflineEngine._make_record(raw, 0) is None



def test_offline_engine_skips_checkpointed_chunks_and_emits_new_checkpoint():
    engine = OfflineEngine(model_size="tiny")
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
        "decode_window_id": "0:segment:0",
        "needs_review": False,
        "window_needs_review": False,
        "review_level": "none",
        "window_review_level": "none",
    }
    saved_report = {
        "chunk": 0,
        "language_mode": "forced",
        "language": "en",
        "language_probability": 0.99,
        "raw_segment_count": 1,
        "segment_count": 1,
        "status": "success",
    }

    def fake_transcribe_raw(path, language=None, initial_prompt=None, should_cancel=None):
        calls.append(str(path))
        return {
            "language": "en",
            "language_probability": 0.99,
            "raw_segment_count": 1,
            "segments": [{
                "start": 0.2,
                "end": 0.8,
                "text": "new chunk",
                "needs_review": False,
                "window_needs_review": False,
                "review_level": "none",
                "window_review_level": "none",
                "decode_window_seek": None,
            }],
        }

    engine._transcribe_raw = fake_transcribe_raw
    result = engine.transcribe_chunks(
        [
            {"path": "chunk0.wav", "start": 0.0, "end": 5.0},
            {"path": "chunk1.wav", "start": 5.0, "end": 10.0},
        ],
        language="en",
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

    assert calls == ["chunk1.wav"]
    assert [segment["text"] for segment in result["segments"]] == [
        "saved chunk", "new chunk"
    ]
    assert [record["index"] for record in result["completed_chunks"]] == [0, 1]
    assert [record["index"] for record in emitted] == [1]
    assert len(progress) == 2



def test_offline_engine_refuses_missing_model_without_downloading(monkeypatch):
    engine = OfflineEngine(model_size="tiny")
    monkeypatch.setattr("engines.offline.validate_device_selection", lambda *_args: None)
    monkeypatch.setattr("engines.offline.find_cached_model", lambda _model: None)

    with pytest.raises(ModelNotInstalledError, match="not installed"):
        engine.load_model()
    assert engine.model is None
