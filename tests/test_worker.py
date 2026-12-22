"""Tests for the GUI background worker event contract."""

from __future__ import annotations

from gui import worker as worker_module
from gui.worker import (
    SubtitleExtractionConfig,
    SubtitleExtractionWorker,
    TranscriptionWorker,
    WorkerConfig,
)
from utils import media as media_module
from core.exceptions import OperationCancelledError


def _run_and_join(worker):
    worker.start()
    assert worker._thread is not None
    worker._thread.join(timeout=5)
    assert not worker.is_running()
    return worker.drain()


def test_worker_emits_progress_and_done_events(monkeypatch, tmp_path):
    def fake_process_video(**kwargs):
        kwargs["progress_callback"]("transcription", 1, 1)
        return {"segments": [{"text": "hello"}], "output_path": "out.srt"}

    monkeypatch.setattr(worker_module, "process_video", fake_process_video)
    worker = TranscriptionWorker(WorkerConfig(video_path=str(tmp_path / "ep.mkv")))

    events = _run_and_join(worker)

    assert [event.kind for event in events] == ["progress", "done"]
    assert events[-1].result["output_path"] == "out.srt"


def test_worker_waits_for_gui_review_before_finishing(monkeypatch, tmp_path):
    def fake_process_video(**kwargs):
        assert kwargs["review_callback"]({"segments": [], "quality_report": {}}) is True
        return {"segments": [], "output_path": "out.srt", "export_approved": True}

    monkeypatch.setattr(worker_module, "process_video", fake_process_video)
    worker = TranscriptionWorker(WorkerConfig(video_path=str(tmp_path / "ep.mkv")))
    worker.start()
    assert worker._thread is not None

    import time
    deadline = time.monotonic() + 2
    review_event = None
    while time.monotonic() < deadline and review_event is None:
        for event in worker.drain():
            if event.kind == "review_required":
                review_event = event
        time.sleep(0.01)
    assert review_event is not None
    assert review_event.result == {"segments": [], "quality_report": {}}
    assert worker.is_running()

    worker.respond_to_review(True)
    worker._thread.join(timeout=5)
    assert not worker.is_running()
    assert [event.kind for event in worker.drain()] == ["done"]


def test_worker_cancellation_releases_pending_review(monkeypatch, tmp_path):
    def fake_process_video(**kwargs):
        approved = kwargs["review_callback"]({"segments": []})
        return {"segments": [], "export_approved": approved}

    monkeypatch.setattr(worker_module, "process_video", fake_process_video)
    worker = TranscriptionWorker(WorkerConfig(video_path=str(tmp_path / "ep.mkv")))
    worker.start()
    assert worker._thread is not None

    import time
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        events = worker.drain()
        if any(event.kind == "review_required" for event in events):
            break
        time.sleep(0.01)
    worker.cancel()
    worker._thread.join(timeout=5)
    assert not worker.is_running()
    assert any(event.kind == "cancelled" for event in worker.drain())


def test_worker_emits_cancelled_event(monkeypatch, tmp_path):
    def fake_process_video(**kwargs):
        raise OperationCancelledError("cancelled in test")

    monkeypatch.setattr(worker_module, "process_video", fake_process_video)
    worker = TranscriptionWorker(WorkerConfig(video_path=str(tmp_path / "ep.mkv")))

    events = _run_and_join(worker)

    assert len(events) == 1
    assert events[0].kind == "cancelled"
    assert events[0].message == "cancelled in test"


def test_worker_emits_error_event(monkeypatch, tmp_path):
    def fake_process_video(**kwargs):
        raise ValueError("synthetic failure")

    monkeypatch.setattr(worker_module, "process_video", fake_process_video)
    worker = TranscriptionWorker(WorkerConfig(video_path=str(tmp_path / "ep.mkv")))

    events = _run_and_join(worker)

    assert len(events) == 1
    assert events[0].kind == "error"
    assert events[0].error_type == "ValueError"
    assert "synthetic failure" in events[0].message
    assert "ValueError" in events[0].traceback_text



def test_worker_forwards_resume_checkpoint_and_persists_each_chunk(monkeypatch, tmp_path):
    saved = []
    supplied_checkpoint = {
        "version": 1,
        "fingerprint": {"media_path": "episode.mkv"},
        "total_chunks": 2,
        "completed_chunks": [
            {
                "index": 0,
                "start": 0.0,
                "end": 5.0,
                "segments": [],
                "report": {"status": "success"},
            }
        ],
    }

    monkeypatch.setattr(
        worker_module,
        "save_resume_checkpoint",
        lambda project_path, payload: saved.append((project_path, payload)),
    )

    def fake_process_video(**kwargs):
        assert kwargs["resume_checkpoint"] == supplied_checkpoint
        assert kwargs["checkpoint_callback"] is not None
        kwargs["checkpoint_callback"]({
            "version": 1,
            "fingerprint": {"media_path": "episode.mkv"},
            "total_chunks": 2,
            "completed_chunks": supplied_checkpoint["completed_chunks"] + [{
                "index": 1,
                "start": 5.0,
                "end": 10.0,
                "segments": [],
                "report": {"status": "success"},
            }],
        })
        return {
            "segments": [{"start": 0.0, "end": 1.0, "text": "hello"}],
            "output_path": "out.srt",
            "resume_checkpoint": None,
        }

    monkeypatch.setattr(worker_module, "process_video", fake_process_video)
    worker = TranscriptionWorker(
        WorkerConfig(
            video_path=str(tmp_path / "episode.mkv"),
            project_path=str(tmp_path / "project"),
            resume_checkpoint=supplied_checkpoint,
        )
    )
    events = _run_and_join(worker)

    assert [event.kind for event in events] == ["done"]
    assert saved == [(
        str(tmp_path / "project"),
        {
            "version": 1,
            "fingerprint": {"media_path": "episode.mkv"},
            "total_chunks": 2,
            "completed_chunks": supplied_checkpoint["completed_chunks"] + [{
                "index": 1,
                "start": 5.0,
                "end": 10.0,
                "segments": [],
                "report": {"status": "success"},
            }],
        },
    )]



def test_subtitle_extraction_worker_removes_output_on_late_cancellation(
    monkeypatch, tmp_path
):
    output_path = tmp_path / "recognized.srt"
    holder = {}

    def fake_extract(*_args, **_kwargs):
        output_path.write_text(
            "1\\n00:00:01,000 --> 00:00:02,000\\nHello\\n",
            encoding="utf-8",
        )
        holder["worker"].cancel()
        return output_path

    monkeypatch.setattr(media_module, "extract_pgs_subtitle_track", fake_extract)
    worker = SubtitleExtractionWorker(
        SubtitleExtractionConfig(
            media_path=str(tmp_path / "episode.mkv"),
            subtitle_stream_index=4,
            ocr_language="eng",
            output_dir=str(tmp_path),
        )
    )
    holder["worker"] = worker
    worker.start()
    assert worker._thread is not None
    worker._thread.join(timeout=5)

    assert not worker.is_running()
    events = worker.drain()
    assert [event.kind for event in events] == ["cancelled"]
    assert not output_path.exists()


def test_subtitle_extraction_worker_forwards_cancellation_callback(
    monkeypatch, tmp_path
):
    observed = {}

    def fake_extract(*_args, **kwargs):
        observed["should_cancel"] = kwargs["should_cancel"]
        assert observed["should_cancel"]() is False
        raise OperationCancelledError("PGS OCR cancelled during extraction")

    monkeypatch.setattr(media_module, "extract_pgs_subtitle_track", fake_extract)
    worker = SubtitleExtractionWorker(
        SubtitleExtractionConfig(
            media_path=str(tmp_path / "episode.mkv"),
            subtitle_stream_index=4,
            ocr_language="eng",
        )
    )

    events = _run_and_join(worker)

    assert callable(observed["should_cancel"])
    assert [event.kind for event in events] == ["cancelled"]
    assert events[0].message == "PGS OCR cancelled during extraction"


def test_subtitle_extraction_worker_reports_ocr_failure_with_traceback(
    monkeypatch, tmp_path
):
    def fake_extract(*_args, **_kwargs):
        raise RuntimeError("OCR model could not be loaded")

    monkeypatch.setattr(media_module, "extract_pgs_subtitle_track", fake_extract)
    worker = SubtitleExtractionWorker(
        SubtitleExtractionConfig(
            media_path=str(tmp_path / "episode.mkv"),
            subtitle_stream_index=4,
            ocr_language="jpn",
        )
    )

    events = _run_and_join(worker)

    assert len(events) == 1
    assert events[0].kind == "error"
    assert events[0].error_type == "RuntimeError"
    assert events[0].message == "OCR model could not be loaded"
    assert "RuntimeError" in events[0].traceback_text

