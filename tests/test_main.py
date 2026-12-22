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
    progress = []
    fake_engine = FakeOfflineEngine()

    monkeypatch.setattr(main, "extract_audio", lambda *a, **k: audio)
    monkeypatch.setattr(main, "split_audio", lambda *a, **k: chunks)
    monkeypatch.setattr(main, "OfflineEngine", lambda **_kwargs: fake_engine)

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
    assert result["raw_segments"][0]["text"] == "Test subtitle"
    assert result["quality_report"]["score"] == 100
    assert result["quality_report"]["issue_count"] == 0
    assert result["output_paths"]["srt"] == str(output)
    assert result["engine"] == "offline"
    assert result["device"] == "cpu"
    assert result["compute_type"] == "int8"
    assert audio.exists()
    assert fake_engine.unloaded is True
    assert any(stage == "transcription" for stage, _, _ in progress)


def test_process_video_requests_approval_before_writing_exports(tmp_path, monkeypatch):
    video = tmp_path / "episode.mkv"
    video.write_bytes(b"video")
    audio = tmp_path / "episode.wav"
    audio.write_bytes(b"audio")
    chunks = [{"path": tmp_path / "chunk.wav", "start": 0.0, "end": 2.0}]
    monkeypatch.setattr(main, "extract_audio", lambda *a, **k: audio)
    monkeypatch.setattr(main, "split_audio", lambda *a, **k: chunks)
    monkeypatch.setattr(main, "OfflineEngine", lambda **_kwargs: FakeOfflineEngine())
    reviewed = []

    def approve(result):
        reviewed.append(result)
        assert result["export_pending"] is True
        assert result["segments"][0]["text"] == "Test subtitle"
        assert result["quality_report"]["score"] == 100
        assert all(not Path(path).exists() for path in result["output_paths"].values())
        return True

    result = main.process_video(
        video_path=video,
        engine_name="offline",
        language="en",
        output_dir=tmp_path / "exports",
        review_callback=approve,
    )

    assert len(reviewed) == 1
    assert result["export_approved"] is True
    assert result["export_pending"] is False
    assert Path(result["output_path"]).is_file()


def test_process_video_declined_review_writes_no_exports(tmp_path, monkeypatch):
    video = tmp_path / "episode.mkv"
    video.write_bytes(b"video")
    audio = tmp_path / "episode.wav"
    audio.write_bytes(b"audio")
    chunks = [{"path": tmp_path / "chunk.wav", "start": 0.0, "end": 2.0}]
    monkeypatch.setattr(main, "extract_audio", lambda *a, **k: audio)
    monkeypatch.setattr(main, "split_audio", lambda *a, **k: chunks)
    monkeypatch.setattr(main, "OfflineEngine", lambda **_kwargs: FakeOfflineEngine())

    result = main.process_video(
        video_path=video,
        engine_name="offline",
        language="en",
        output_dir=tmp_path / "exports",
        review_callback=lambda _result: False,
    )

    assert result["export_approved"] is False
    assert result["export_pending"] is False
    assert result["segments"][0]["text"] == "Test subtitle"
    assert result["output_paths"] == {}
    assert result["output_path"] is None
    assert result["proposed_output_paths"]
    assert all(not Path(path).exists() for path in result["proposed_output_paths"].values())


def test_process_video_retains_audio_when_transcription_fails(tmp_path, monkeypatch):
    video = tmp_path / "episode.mkv"
    video.write_bytes(b"video")
    audio = tmp_path / "episode.wav"
    audio.write_bytes(b"audio")
    chunks = [{"path": tmp_path / "chunk.wav", "start": 0.0, "end": 2.0}]
    class BrokenEngine(FakeOfflineEngine):
        def transcribe_chunks(self, *args, **kwargs):
            raise RuntimeError("synthetic failure")

    monkeypatch.setattr(main, "extract_audio", lambda *a, **k: audio)
    monkeypatch.setattr(main, "split_audio", lambda *a, **k: chunks)
    monkeypatch.setattr(main, "OfflineEngine", lambda **_kwargs: BrokenEngine())

    with pytest.raises(RuntimeError, match="synthetic failure"):
        main.process_video(
            video_path=video,
            engine_name="offline",
            model_size="tiny",
            output_dir=tmp_path / "exports",
        )

    assert audio.exists()


def test_main_launches_gui_when_no_arguments_are_given(monkeypatch):
    launched = []

    monkeypatch.setattr(main, "setup_logging", lambda: None)
    monkeypatch.setattr(main, "_check_config_or_warn", lambda: None)

    from gui import interface

    monkeypatch.setattr(interface, "run_gui", lambda: launched.append(True))

    assert main.main() == 0
    assert launched == [True]


def test_process_video_exports_selected_vtt_and_raw_txt(tmp_path, monkeypatch):
    video = tmp_path / "episode.mkv"
    video.write_bytes(b"video")
    audio = tmp_path / "episode.wav"
    audio.write_bytes(b"audio")
    chunks = [{"path": tmp_path / "chunk.wav", "start": 0.0, "end": 2.0}]

    class RawTextEngine(FakeOfflineEngine):
        def transcribe_chunks(self, *args, **kwargs):
            return {
                "engine": "offline",
                "language": "zh",
                "segments": [
                    {"start": 1.0, "end": 2.0, "text": " 第二句 "},
                    {"start": 0.0, "end": 0.8, "text": " 第一句 "},
                ],
                "errors": [],
            }

    monkeypatch.setattr(main, "extract_audio", lambda *a, **k: audio)
    monkeypatch.setattr(main, "split_audio", lambda *a, **k: chunks)
    monkeypatch.setattr(main, "OfflineEngine", lambda **_kwargs: RawTextEngine())

    result = main.process_video(
        video_path=video,
        engine_name="offline",
        model_size="tiny",
        output_dir=tmp_path / "exports",
        export_formats=("vtt", "txt"),
    )

    assert set(result["output_paths"]) == {"vtt", "txt"}
    vtt = Path(result["output_paths"]["vtt"]).read_text(encoding="utf-8")
    assert vtt.startswith("WEBVTT")
    assert vtt.index("第一句") < vtt.index("第二句")
    txt = Path(result["output_paths"]["txt"]).read_text(encoding="utf-8")
    assert txt == " 第二句 \n 第一句 \n"
    assert "-->" not in txt
    assert "00:00:" not in txt
    assert Path(result["output_path"]).suffix == ".vtt"


def test_process_video_rejects_empty_export_selection(tmp_path):
    video = tmp_path / "episode.mkv"
    video.write_bytes(b"video")

    with pytest.raises(ValueError, match="at least one"):
        main.process_video(video_path=video, export_formats=())



def test_process_video_accepts_standalone_flac_audio_input(tmp_path, monkeypatch):
    audio_input = tmp_path / "voice_track.flac"
    audio_input.write_bytes(b"audio")
    extracted_wav = tmp_path / "extracted.wav"
    extracted_wav.write_bytes(b"wav")
    chunks = [{"path": tmp_path / "chunk.wav", "start": 0.0, "end": 1.0}]

    monkeypatch.setattr(main, "extract_audio", lambda *_args, **_kwargs: extracted_wav)
    monkeypatch.setattr(main, "split_audio", lambda *_args, **_kwargs: chunks)
    monkeypatch.setattr(main, "OfflineEngine", lambda **_kwargs: FakeOfflineEngine())

    result = main.process_video(
        video_path=audio_input,
        engine_name="offline",
        model_size="tiny",
        output_dir=tmp_path / "exports",
    )

    assert Path(result["output_path"]).name.startswith("voice_track_")
    assert Path(result["output_path"]).is_file()



def test_process_video_passes_selected_audio_stream_to_extractor(tmp_path, monkeypatch):
    media_file = tmp_path / "multi_track.mkv"
    media_file.write_bytes(b"media")
    extracted_wav = tmp_path / "selected.wav"
    extracted_wav.write_bytes(b"wav")
    chunks = [{"path": tmp_path / "chunk.wav", "start": 0.0, "end": 1.0}]
    selected = {}

    def fake_extract(path, output_path=None, should_cancel=None, audio_stream_index=None):
        selected["path"] = Path(path)
        selected["stream_index"] = audio_stream_index
        return extracted_wav

    monkeypatch.setattr(main, "extract_audio", fake_extract)
    monkeypatch.setattr(main, "split_audio", lambda *_args, **_kwargs: chunks)
    monkeypatch.setattr(main, "OfflineEngine", lambda **_kwargs: FakeOfflineEngine())

    result = main.process_video(
        video_path=media_file,
        engine_name="offline",
        model_size="tiny",
        output_dir=tmp_path / "exports",
        audio_stream_index=4,
    )

    assert selected == {"path": media_file, "stream_index": 4}
    assert result["audio_stream_index"] == 4



def test_process_video_resumes_completed_chunks_and_clears_checkpoint_after_export(
    tmp_path, monkeypatch
):
    video = tmp_path / "episode.mkv"
    video.write_bytes(b"video")
    audio = tmp_path / "episode.wav"
    audio.write_bytes(b"audio")
    chunks = [{"path": tmp_path / "chunk.wav", "start": 0.0, "end": 2.0}]
    checkpoint_writes = []
    fake_engine = None

    class ResumeAwareEngine(FakeOfflineEngine):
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
            if on_chunk_done:
                for _ in chunks:
                    on_chunk_done()
            return {
                "engine": "offline",
                "language": "en",
                "language_probability": 0.99,
                "segments": [
                    {"start": 0.0, "end": 1.0, "text": "Previously completed"},
                ],
                "errors": [],
            }

    fake_engine = ResumeAwareEngine()
    monkeypatch.setattr(main, "extract_audio", lambda *a, **k: audio)
    monkeypatch.setattr(main, "split_audio", lambda *a, **k: chunks)
    monkeypatch.setattr(main, "OfflineEngine", lambda **_kwargs: fake_engine)

    settings = {
        "engine": "offline",
        "model_size": "tiny",
        "device": "cpu",
        "compute_type": "int8",
        "language": "en",
        "initial_prompt": None,
        "chunk_length": 30.0,
        "overlap": 3.0,
        "audio_stream_index": None,
    }
    from core.projects import build_resume_fingerprint

    checkpoint = {
        "version": 1,
        "fingerprint": build_resume_fingerprint(video, settings),
        "total_chunks": 1,
        "completed_chunks": [{
            "index": 0,
            "start": 0.0,
            "end": 2.0,
            "segments": [],
            "report": {"chunk": 0, "status": "success"},
        }],
    }

    result = main.process_video(
        video_path=video,
        engine_name="offline",
        model_size="tiny",
        language="en",
        output_dir=tmp_path / "exports",
        resume_checkpoint=checkpoint,
        checkpoint_callback=checkpoint_writes.append,
    )

    assert fake_engine.received_completed == checkpoint["completed_chunks"]
    assert result["completed_chunk_count"] == 1
    assert result["total_chunks"] == 1
    assert result["resume_checkpoint"] is None
    assert checkpoint_writes == [None]
    assert Path(result["output_path"]).is_file()



def test_process_video_retains_audio_when_resume_checkpoint_is_invalid(
    tmp_path, monkeypatch
):
    video = tmp_path / "episode.mkv"
    video.write_bytes(b"video")
    audio = tmp_path / "episode.wav"
    audio.write_bytes(b"audio")
    chunks = [{"path": tmp_path / "chunk.wav", "start": 0.0, "end": 2.0}]
    monkeypatch.setattr(main, "extract_audio", lambda *a, **k: audio)
    monkeypatch.setattr(main, "split_audio", lambda *a, **k: chunks)

    with pytest.raises(ValueError, match="does not match"):
        main.process_video(
            video_path=video,
            engine_name="offline",
            model_size="tiny",
            output_dir=tmp_path / "exports",
            resume_checkpoint={
                "total_chunks": 1,
                "fingerprint": {"wrong": True},
                "completed_chunks": [],
            },
        )

    assert audio.exists()



def test_project_transcription_stores_audio_and_chunks_in_project_folders(tmp_path, monkeypatch):
    from core.projects import create_project

    video = tmp_path / "episode.mkv"
    video.write_bytes(b"video")
    project = create_project("Project intermediates", video, tmp_path / "projects")
    project_root = Path(project["project_path"])
    audio = project_root / "audio" / "episode_audio.wav"
    audio.write_bytes(b"audio")
    chunks = [{
        "path": project_root / "chunks" / "run_1" / "chunk_000.wav",
        "start": 0.0,
        "end": 2.0,
    }]
    captured = {}

    def extract(_video, output_path=None, **_kwargs):
        captured["audio_path"] = Path(output_path)
        return audio

    def split(_audio, output_dir=None, **_kwargs):
        captured["chunk_dir"] = Path(output_dir)
        return chunks

    monkeypatch.setattr(main, "extract_audio", extract)
    monkeypatch.setattr(main, "split_audio", split)
    monkeypatch.setattr(main, "OfflineEngine", lambda **_kwargs: FakeOfflineEngine())

    main.process_video(
        video_path=video,
        engine_name="offline",
        model_size="tiny",
        output_dir=tmp_path / "custom_exports",
        project_path=project_root,
    )

    assert captured["audio_path"].parent == project_root / "audio"
    assert captured["chunk_dir"] == project_root / "chunks"



def test_process_video_falls_back_to_installed_offline_model(tmp_path, monkeypatch):
    from engines.cloudflare import CloudflareTransientError

    video = tmp_path / "episode.mkv"
    video.write_bytes(b"video")
    audio = tmp_path / "episode.wav"
    audio.write_bytes(b"audio")
    chunks = [{"path": tmp_path / "chunk.wav", "start": 0.0, "end": 2.0}]
    fake_engine = FakeOfflineEngine()

    class FailingCloudflareEngine:
        def __init__(self, **_kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def transcribe_chunks(self, *_args, **_kwargs):
            raise CloudflareTransientError("network unavailable")

    monkeypatch.setattr(main, "extract_audio", lambda *a, **k: audio)
    monkeypatch.setattr(main, "split_audio", lambda *a, **k: chunks)
    monkeypatch.setattr(main, "CloudflareEngine", FailingCloudflareEngine)
    monkeypatch.setattr(main, "find_cached_model", lambda _model: tmp_path / "cached-model")
    monkeypatch.setattr(main, "OfflineEngine", lambda **_kwargs: fake_engine)

    result = main.process_video(
        video_path=video,
        engine_name="cloudflare",
        model_size="small",
        output_dir=tmp_path / "exports",
    )

    assert result["engine"] == "offline"
    assert result["engine_fallback"] is True
    assert result["fallback_reason"] == "network unavailable"
    assert result["segments"][0]["text"] == "Test subtitle"
    assert fake_engine.unloaded is True


def test_process_video_does_not_fallback_without_cached_model(tmp_path, monkeypatch):
    from engines.cloudflare import CloudflareTransientError

    video = tmp_path / "episode.mkv"
    video.write_bytes(b"video")
    audio = tmp_path / "episode.wav"
    audio.write_bytes(b"audio")
    chunks = [{"path": tmp_path / "chunk.wav", "start": 0.0, "end": 2.0}]

    class FailingCloudflareEngine:
        def __init__(self, **_kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def transcribe_chunks(self, *_args, **_kwargs):
            raise CloudflareTransientError("network unavailable")

    monkeypatch.setattr(main, "extract_audio", lambda *a, **k: audio)
    monkeypatch.setattr(main, "split_audio", lambda *a, **k: chunks)
    monkeypatch.setattr(main, "CloudflareEngine", FailingCloudflareEngine)
    monkeypatch.setattr(main, "find_cached_model", lambda _model: None)

    with pytest.raises(RuntimeError, match="No compatible local"):
        main.process_video(
            video_path=video,
            engine_name="cloudflare",
            model_size="small",
            output_dir=tmp_path / "exports",
        )
