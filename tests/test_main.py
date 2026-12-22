"""Integration tests for the video-processing orchestration layer."""

from __future__ import annotations

from pathlib import Path

import pytest

import main


class FakeOfflineEngine:
    def __init__(self, model_size="small"):
        self.model_size = model_size
        self.unloaded = False

    def load_model(self):
        return None

    def unload_model(self):
        self.unloaded = True

    def transcribe_chunks(
        self, chunks, language=None, initial_prompt=None,
        on_chunk_done=None, should_cancel=None
    ):
        if on_chunk_done:
            for _ in chunks:
                on_chunk_done()
        return {
            "engine": "offline",
            "language": language or "en",
            "language_probability": 0.99,
            "segments": [
                {"start": 0.0, "end": 1.0, "text": "Test subtitle"},
            ],
            "chunk_reports": [],
            "errors": [],
        }


def test_process_video_runs_pipeline_and_exports_srt(tmp_path, monkeypatch):
    video = tmp_path / "episode.mkv"
    video.write_bytes(b"video")
    audio = tmp_path / "episode.wav"
    audio.write_bytes(b"audio")
    chunks = [{"path": tmp_path / "chunk.wav", "start": 0.0, "end": 2.0}]
    cleaned = []
    progress = []
    fake_engine = FakeOfflineEngine()

    monkeypatch.setattr(main, "extract_audio", lambda *a, **k: audio)
    monkeypatch.setattr(main, "split_audio", lambda *a, **k: chunks)
    monkeypatch.setattr(main, "cleanup_chunks", lambda value: cleaned.append(value))
    monkeypatch.setattr(main, "OfflineEngine", lambda model_size: fake_engine)

    result = main.process_video(
        video_path=video,
        engine_name="offline",
        model_size="tiny",
        language="en",
        output_dir=tmp_path / "exports",
        progress_callback=lambda *args: progress.append(args),
    )

    output = Path(result["output_path"])
    assert output.is_file()
    assert "Test subtitle" in output.read_text(encoding="utf-8")
    assert result["segments"][0]["text"] == "Test subtitle"
    assert result["engine"] == "offline"
    assert cleaned == [chunks]
    assert fake_engine.unloaded is True
    assert any(stage == "transcription" for stage, _, _ in progress)


def test_process_video_cleans_chunks_when_transcription_fails(tmp_path, monkeypatch):
    video = tmp_path / "episode.mkv"
    video.write_bytes(b"video")
    audio = tmp_path / "episode.wav"
    audio.write_bytes(b"audio")
    chunks = [{"path": tmp_path / "chunk.wav", "start": 0.0, "end": 2.0}]
    cleaned = []

    class BrokenEngine(FakeOfflineEngine):
        def transcribe_chunks(self, *args, **kwargs):
            raise RuntimeError("synthetic failure")

    monkeypatch.setattr(main, "extract_audio", lambda *a, **k: audio)
    monkeypatch.setattr(main, "split_audio", lambda *a, **k: chunks)
    monkeypatch.setattr(main, "cleanup_chunks", lambda value: cleaned.append(value))
    monkeypatch.setattr(main, "OfflineEngine", lambda model_size: BrokenEngine())

    with pytest.raises(RuntimeError, match="synthetic failure"):
        main.process_video(
            video_path=video,
            engine_name="offline",
            model_size="tiny",
            output_dir=tmp_path / "exports",
        )

    assert cleaned == [chunks]



def test_main_launches_gui_when_no_arguments_are_given(monkeypatch):
    launched = []

    monkeypatch.setattr(main, "setup_logging", lambda: None)
    monkeypatch.setattr(main, "_check_config_or_warn", lambda: None)

    from gui import interface

    monkeypatch.setattr(interface, "run_gui", lambda: launched.append(True))

    assert main.main([]) == 0
    assert launched == [True]


def test_main_cli_flag_keeps_interactive_terminal_workflow(monkeypatch, tmp_path):
    video = tmp_path / "episode.mkv"
    video.write_bytes(b"video")
    calls = []

    monkeypatch.setattr(main, "setup_logging", lambda: None)
    monkeypatch.setattr(main, "_check_config_or_warn", lambda: None)
    monkeypatch.setattr("builtins.input", lambda _prompt: str(video))
    monkeypatch.setattr(main, "_ask_for_engine", lambda: "offline")
    monkeypatch.setattr(
        main,
        "process_video",
        lambda **kwargs: calls.append(kwargs) or {
            "engine": "offline",
            "segments": [],
            "output_path": str(tmp_path / "episode.srt"),
            "performance": {},
        },
    )
    monkeypatch.setattr(main, "_print_result", lambda _result: None)

    assert main.main(["--cli"]) == 0
    assert len(calls) == 1
    assert calls[0]["video_path"] == str(video)
