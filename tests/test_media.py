"""Tests for FFprobe metadata inspection and stream mapping."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from core.exceptions import OperationCancelledError
from utils import audio as audio_module
from utils import media as media_module


def test_probe_media_returns_video_and_audio_stream_metadata(tmp_path, monkeypatch):
    media_file = tmp_path / "episode.mkv"
    media_file.write_bytes(b"media")
    payload = {
        "format": {"duration": "125.5", "format_name": "matroska,webm"},
        "streams": [
            {
                "index": 0, "codec_type": "video", "codec_name": "h264",
                "width": 1920, "height": 1080, "avg_frame_rate": "24000/1001",
            },
            {
                "index": 1, "codec_type": "audio", "codec_name": "aac",
                "sample_rate": "48000", "channels": 2,
                "tags": {"language": "zh", "title": "Mandarin"},
            },
            {
                "index": 2, "codec_type": "audio", "codec_name": "aac",
                "sample_rate": "44100", "channels": 2,
                "tags": {"language": "en", "title": "English"},
            },
            {
                "index": 3, "codec_type": "subtitle", "codec_name": "subrip",
                "tags": {"language": "fa", "title": "Persian"},
            },
            {
                "index": 4, "codec_type": "subtitle", "codec_name": "hdmv_pgs_subtitle",
                "tags": {"language": "jpn", "title": "Japanese Signs"},
            },
        ],
    }
    monkeypatch.setattr(media_module, "_require_binary", lambda _name: "ffprobe")
    monkeypatch.setattr(
        media_module,
        "_run_cancellable",
        lambda *_args, **_kwargs: (0, json.dumps(payload), ""),
    )

    result = media_module.probe_media(media_file)

    assert result["duration"] == 125.5
    assert result["format_name"] == "matroska,webm"
    assert result["video_streams"][0]["width"] == 1920
    assert result["video_streams"][0]["frame_rate"] == pytest.approx(24000 / 1001)
    assert [track["index"] for track in result["audio_streams"]] == [1, 2]
    assert result["audio_streams"][0]["language"] == "zh"
    assert result["audio_streams"][1]["title"] == "English"
    assert [track["index"] for track in result["subtitle_streams"]] == [3, 4]
    assert result["subtitle_streams"][0]["extractable"] is True
    assert result["subtitle_streams"][0]["output_format"] == "srt"
    assert result["subtitle_streams"][1]["extractable"] is False
    assert result["subtitle_streams"][1]["ocr_supported"] is True


def test_probe_media_rejects_invalid_json(tmp_path, monkeypatch):
    media_file = tmp_path / "episode.mkv"
    media_file.write_bytes(b"media")
    monkeypatch.setattr(media_module, "_require_binary", lambda _name: "ffprobe")
    monkeypatch.setattr(
        media_module, "_run_cancellable",
        lambda *_args, **_kwargs: (0, "{invalid", ""),
    )

    with pytest.raises(RuntimeError, match="invalid JSON"):
        media_module.probe_media(media_file)


def test_extract_audio_maps_the_selected_global_stream_index(tmp_path, monkeypatch):
    media_file = tmp_path / "multi_track.mkv"
    media_file.write_bytes(b"media")
    captured = {}

    monkeypatch.setattr(audio_module, "_require_binary", lambda _name: "ffmpeg")

    def fake_run(command, **_kwargs):
        captured["command"] = command
        Path(command[-1]).write_bytes(b"wav-data")
        return 0, "", ""

    monkeypatch.setattr(audio_module, "_run_cancellable", fake_run)
    output = audio_module.extract_audio(
        media_file,
        output_path=tmp_path / "selected.wav",
        audio_stream_index=2,
    )
    try:
        command = captured["command"]
        map_position = command.index("-map")
        assert command[map_position + 1] == "0:2"
        assert output.read_bytes() == b"wav-data"
    finally:
        output.unlink(missing_ok=True)


def test_extract_audio_rejects_invalid_stream_index(tmp_path):
    media_file = tmp_path / "input.mkv"
    media_file.write_bytes(b"media")
    with pytest.raises(ValueError, match="cannot be negative"):
        audio_module.extract_audio(media_file, audio_stream_index=-1)



def test_extract_subtitle_track_maps_and_exports_text_subrip(tmp_path, monkeypatch):
    media_file = tmp_path / "episode.mkv"
    media_file.write_bytes(b"media")
    captured = {}

    monkeypatch.setattr(
        media_module,
        "probe_media",
        lambda _path: {
            "subtitle_streams": [
                {
                    "index": 3, "codec": "subrip", "extractable": True,
                    "output_format": "srt",
                }
            ]
        },
    )
    monkeypatch.setattr(media_module, "_require_binary", lambda _name: "ffmpeg")

    def fake_run(command, **_kwargs):
        captured["command"] = command
        Path(command[-1]).write_text(
            "1\\n00:00:00,000 --> 00:00:01,000\\nسلام\\n",
            encoding="utf-8",
        )
        return 0, "", ""

    monkeypatch.setattr(media_module, "_run_cancellable", fake_run)
    output = media_module.extract_subtitle_track(
        media_file, subtitle_stream_index=3, output_dir=tmp_path / "exports"
    )
    command = captured["command"]

    assert output.suffix == ".srt"
    assert command[command.index("-map") + 1] == "0:3"
    assert command[command.index("-c:s") + 1] == "copy"
    assert "سلام" in output.read_text(encoding="utf-8")


def test_extract_subtitle_track_rejects_bitmap_subtitles(tmp_path, monkeypatch):
    media_file = tmp_path / "episode.mkv"
    media_file.write_bytes(b"media")
    monkeypatch.setattr(
        media_module,
        "probe_media",
        lambda _path: {
            "subtitle_streams": [
                {
                    "index": 5, "codec": "hdmv_pgs_subtitle",
                    "extractable": False, "output_format": None,
                }
            ]
        },
    )

    with pytest.raises(ValueError, match="without OCR"):
        media_module.extract_subtitle_track(
            media_file, subtitle_stream_index=5, output_dir=tmp_path
        )



def test_extract_pgs_subtitle_track_extracts_selected_stream_and_runs_ocr(tmp_path, monkeypatch):
    from core.projects import create_project

    media_file = tmp_path / "episode.mkv"
    media_file.write_bytes(b"media")
    project = create_project("PGS project", media_file, tmp_path / "projects")
    project_root = Path(project["project_path"])
    captured = []

    monkeypatch.setattr(
        media_module,
        "probe_media",
        lambda _path: {
            "subtitle_streams": [
                {"index": 4, "codec": "hdmv_pgs_subtitle", "extractable": False}
            ]
        },
    )
    monkeypatch.setattr(media_module.importlib.util, "find_spec", lambda _name: object())
    monkeypatch.setattr(media_module, "_require_binary", lambda _name: "ffmpeg")

    def fake_run(command, **_kwargs):
        captured.append(command)
        if "-m" in command and "pgsrip" in command:
            sup_file = Path(command[-1])
            sup_file.with_suffix(".srt").write_text(
                "1\\n00:00:01,000 --> 00:00:02,000\\nHello\\n",
                encoding="utf-8",
            )
        else:
            Path(command[-1]).write_bytes(b"PGS-SUP-DATA")
        return 0, "", ""

    monkeypatch.setattr(media_module, "_run_cancellable", fake_run)
    output = media_module.extract_pgs_subtitle_track(
        media_file,
        subtitle_stream_index=4,
        ocr_language="eng",
        output_dir=tmp_path / "exports",
        project_path=project_root,
    )

    assert output.name == "episode_subtitle_stream4_eng.srt"
    assert "Hello" in output.read_text(encoding="utf-8")
    extraction_command, ocr_command = captured
    assert extraction_command[extraction_command.index("-map") + 1] == "0:4"
    assert extraction_command[extraction_command.index("-f") + 1] == "sup"
    assert ocr_command[ocr_command.index("--language") + 1] == "eng"
    assert ocr_command[ocr_command.index("--engine") + 1] == "rapidocr"
    assert ocr_command[ocr_command.index("--workers") + 1] == "1"
    retained = list((project_root / "temp").iterdir())
    assert len(retained) == 1
    assert (retained[0] / "track_4.eng.sup").is_file()
    assert (retained[0] / "track_4.eng.srt").is_file()


def test_extract_pgs_subtitle_track_requires_ocr_language(tmp_path):
    media_file = tmp_path / "episode.mkv"
    media_file.write_bytes(b"media")
    with pytest.raises(ValueError, match="valid OCR language code"):
        media_module.extract_pgs_subtitle_track(
            media_file, subtitle_stream_index=2, ocr_language="", output_dir=tmp_path
        )


def test_extract_pgs_subtitle_track_rejects_non_pgs_stream(tmp_path, monkeypatch):
    media_file = tmp_path / "episode.mkv"
    media_file.write_bytes(b"media")
    monkeypatch.setattr(
        media_module,
        "probe_media",
        lambda _path: {
            "subtitle_streams": [
                {"index": 2, "codec": "subrip", "extractable": True}
            ]
        },
    )
    with pytest.raises(ValueError, match="not PGS"):
        media_module.extract_pgs_subtitle_track(
            media_file, subtitle_stream_index=2, ocr_language="eng", output_dir=tmp_path
        )


def test_extract_pgs_subtitle_track_reports_missing_optional_dependency(tmp_path, monkeypatch):
    media_file = tmp_path / "episode.mkv"
    media_file.write_bytes(b"media")
    monkeypatch.setattr(
        media_module,
        "probe_media",
        lambda _path: {
            "subtitle_streams": [
                {"index": 2, "codec": "hdmv_pgs_subtitle", "extractable": False}
            ]
        },
    )
    monkeypatch.setattr(media_module.importlib.util, "find_spec", lambda _name: None)
    with pytest.raises(RuntimeError, match="requirements-ocr.txt"):
        media_module.extract_pgs_subtitle_track(
            media_file, subtitle_stream_index=2, ocr_language="eng", output_dir=tmp_path
        )



def test_extract_pgs_subtitle_track_retains_intermediates_when_cancelled_after_ocr(
    tmp_path, monkeypatch
):
    media_file = tmp_path / "episode.mkv"
    media_file.write_bytes(b"media")
    output_dir = tmp_path / "exports"
    cancelled = {"value": False}

    monkeypatch.setattr(
        media_module,
        "probe_media",
        lambda _path: {
            "subtitle_streams": [
                {"index": 4, "codec": "hdmv_pgs_subtitle", "extractable": False}
            ]
        },
    )
    monkeypatch.setattr(media_module.importlib.util, "find_spec", lambda _name: object())
    monkeypatch.setattr(media_module, "_require_binary", lambda _name: "ffmpeg")

    def fake_run(command, **_kwargs):
        if "-m" in command and "pgsrip" in command:
            sup_file = Path(command[-1])
            sup_file.with_suffix(".srt").write_text(
                "1\\n00:00:01,000 --> 00:00:02,000\\nHello\\n",
                encoding="utf-8",
            )
            cancelled["value"] = True
        else:
            Path(command[-1]).write_bytes(b"PGS-SUP-DATA")
        return 0, "", ""

    monkeypatch.setattr(media_module, "_run_cancellable", fake_run)

    with pytest.raises(OperationCancelledError, match="PGS OCR cancelled"):
        media_module.extract_pgs_subtitle_track(
            media_file,
            subtitle_stream_index=4,
            ocr_language="eng",
            output_dir=output_dir,
            should_cancel=lambda: cancelled["value"],
        )

    work_dirs = list(output_dir.iterdir())
    assert len(work_dirs) == 1
    assert work_dirs[0].is_dir()
    assert (work_dirs[0] / "track_4.eng.sup").is_file()
    assert (work_dirs[0] / "track_4.eng.srt").is_file()
