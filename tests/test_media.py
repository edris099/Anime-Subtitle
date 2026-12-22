"""Tests for FFprobe metadata inspection and stream mapping."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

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
