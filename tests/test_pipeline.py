"""Tests for the engine-facing transcription pipeline."""

from __future__ import annotations

import pytest

from core.exceptions import OperationCancelledError, TranscriptionError
from core.pipeline import TranscriptionPipeline


class FakeEngine:
    def __init__(self, report):
        self.report = report
        self.received = None

    def transcribe_chunks(
        self,
        chunks,
        language=None,
        initial_prompt=None,
        on_chunk_done=None,
        should_cancel=None,
    ):
        self.received = {
            "chunks": chunks,
            "language": language,
            "initial_prompt": initial_prompt,
        }
        return self.report


def test_pipeline_normalizes_and_sorts_segments():
    engine = FakeEngine({
        "language": "en",
        "segments": [
            {"start": 2, "end": 3, "text": " second ", "score": 0.9},
            {"start": 0, "end": 1, "text": "first"},
        ],
    })

    result = TranscriptionPipeline(engine).run(
        [{"path": "chunk.wav", "start": 0, "end": 3}],
        language="en",
        initial_prompt="names",
    )

    assert [item["text"] for item in result["segments"]] == ["first", "second"]
    assert result["segments"][1]["score"] == 0.9
    assert engine.received["language"] == "en"
    assert engine.received["initial_prompt"] == "names"


def test_pipeline_rejects_invalid_segment():
    engine = FakeEngine({
        "segments": [{"start": 3, "end": 2, "text": "invalid"}],
    })

    with pytest.raises(TranscriptionError):
        TranscriptionPipeline(engine).run([])


def test_pipeline_rejects_invalid_report():
    with pytest.raises(TranscriptionError):
        TranscriptionPipeline(FakeEngine(["not", "a", "mapping"])).run([])


def test_pipeline_honors_cancellation_before_engine_call():
    engine = FakeEngine({"segments": []})

    with pytest.raises(OperationCancelledError):
        TranscriptionPipeline(engine).run([], should_cancel=lambda: True)

    assert engine.received is None


def test_pipeline_rejects_non_finite_timestamp():
    engine = FakeEngine({
        "segments": [{"start": float("nan"), "end": 2, "text": "invalid"}],
    })

    with pytest.raises(TranscriptionError):
        TranscriptionPipeline(engine).run([])


def test_pipeline_rejects_non_string_text():
    engine = FakeEngine({
        "segments": [{"start": 0, "end": 1, "text": 123}],
    })

    with pytest.raises(TranscriptionError):
        TranscriptionPipeline(engine).run([])


def test_pipeline_keeps_raw_segments_before_normalizing():
    engine = FakeEngine({
        "segments": [
            {"start": 2, "end": 3, "text": " second "},
            {"start": 0, "end": 1, "text": " first "},
        ],
    })

    result = TranscriptionPipeline(engine).run([])

    assert result["raw_segments"][0]["text"] == " second "
    assert result["raw_segments"][1]["text"] == " first "
    assert [item["text"] for item in result["segments"]] == ["first", "second"]



def test_pipeline_forwards_resume_checkpoint_and_result_callback():
    class ResumeAwareEngine:
        def __init__(self):
            self.received_completed = None
            self.callback = None

        def transcribe_chunks(
            self,
            chunks,
            language=None,
            initial_prompt=None,
            on_chunk_done=None,
            should_cancel=None,
            completed_chunks=None,
            on_chunk_result=None,
        ):
            self.received_completed = completed_chunks
            self.callback = on_chunk_result
            if callable(on_chunk_done):
                on_chunk_done()
            return {
                "segments": [{"start": 0, "end": 1, "text": "saved"}],
                "completed_chunks": completed_chunks,
            }

    engine = ResumeAwareEngine()
    saved = [{"index": 0, "segments": [], "report": {}}]
    marker = {"index": 1, "segments": [], "report": {}}
    result = TranscriptionPipeline(engine).run(
        [{"path": "chunk.wav", "start": 0, "end": 1}],
        completed_chunks=saved,
        on_chunk_result=lambda _record: None,
    )

    assert engine.received_completed == saved
    assert callable(engine.callback)
    assert result["segments"][0]["text"] == "saved"
