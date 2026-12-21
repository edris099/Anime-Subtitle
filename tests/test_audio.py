"""Tests for ``utils.audio``."""

from __future__ import annotations

import math
import shutil
import struct
import subprocess
import wave
from pathlib import Path

import pytest

from utils import audio as audio_module


pytestmark = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
    reason="FFmpeg/FFprobe are required for audio tests.",
)


def _write_sine_wav(path: Path, duration: float = 2.0, rate: int = 16000) -> Path:
    frames = int(duration * rate)
    with wave.open(str(path), "wb") as wav_file:
        wav_file.setnchannels(1)
        wav_file.setsampwidth(2)
        wav_file.setframerate(rate)
        for index in range(frames):
            sample = int(32767 * 0.2 * math.sin(2 * math.pi * 440 * index / rate))
            wav_file.writeframes(struct.pack("<h", sample))
    return path


def test_extract_audio_from_video(tmp_path: Path):
    video_path = tmp_path / "clip.mp4"
    subprocess.run(
        [
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
            "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
            "-f", "lavfi", "-i", "color=c=black:s=320x240:d=2",
            "-shortest", "-c:v", "mpeg4", "-c:a", "aac",
            str(video_path),
        ],
        check=True,
    )

    output = audio_module.extract_audio(video_path, output_path=tmp_path / "out.wav")
    try:
        assert output.exists()
        assert output.suffix == ".wav"
        with wave.open(str(output), "rb") as wav_file:
            assert wav_file.getframerate() == 16000
            assert wav_file.getnchannels() == 1
    finally:
        output.unlink(missing_ok=True)


def test_extract_audio_rejects_missing_file(tmp_path: Path):
    with pytest.raises(FileNotFoundError):
        audio_module.extract_audio(tmp_path / "missing.mp4")


def test_extract_audio_rejects_directory(tmp_path: Path):
    with pytest.raises(ValueError):
        audio_module.extract_audio(tmp_path)


def test_split_audio_produces_expected_chunks(tmp_path: Path):
    wav_path = _write_sine_wav(tmp_path / "sample.wav", duration=7.0)
    chunks = audio_module.split_audio(
        wav_path,
        chunk_length=3.0,
        overlap=1.0,
        output_dir=tmp_path,
    )
    try:
        assert len(chunks) >= 3
        assert all(Path(chunk["path"]).exists() for chunk in chunks)
        assert chunks[0]["start"] == 0.0
        for chunk in chunks:
            assert chunk["end"] > chunk["start"]
    finally:
        audio_module.cleanup_chunks(chunks)


def test_split_audio_rejects_bad_overlap(tmp_path: Path):
    wav_path = _write_sine_wav(tmp_path / "sample.wav", duration=2.0)
    with pytest.raises(ValueError):
        audio_module.split_audio(
            wav_path,
            chunk_length=3.0,
            overlap=3.0,
            output_dir=tmp_path,
        )


def test_extract_audio_never_overwrites_existing_destination(tmp_path: Path):
    source = tmp_path / "source.mp4"
    source.write_bytes(b"source placeholder")
    destination = tmp_path / "out.wav"
    original = b"user data that must be preserved"
    destination.write_bytes(original)

    with pytest.raises(FileExistsError):
        audio_module.extract_audio(source, output_path=destination)

    assert destination.read_bytes() == original


def test_split_audio_uses_isolated_chunk_directories(tmp_path: Path):
    wav_path = _write_sine_wav(tmp_path / "sample.wav", duration=4.0)
    previous_dir = tmp_path / f"{wav_path.stem}_chunks"
    previous_dir.mkdir(parents=True, exist_ok=True)
    stale = previous_dir / "chunk_999.wav"
    stale.write_bytes(b"keep this unrelated file")

    first = audio_module.split_audio(
        wav_path, chunk_length=3.0, overlap=1.0, output_dir=tmp_path
    )
    second = audio_module.split_audio(
        wav_path, chunk_length=3.0, overlap=1.0, output_dir=tmp_path
    )
    try:
        assert Path(first[0]["path"]).parent != Path(second[0]["path"]).parent
        assert stale.read_bytes() == b"keep this unrelated file"
        assert all(Path(chunk["path"]).exists() for chunk in first)
        assert all(Path(chunk["path"]).exists() for chunk in second)
    finally:
        audio_module.cleanup_chunks(first)
        audio_module.cleanup_chunks(second)

def test_cleanup_chunks_is_safe_when_missing(tmp_path: Path):
    """cleanup_chunks must not raise for already-deleted files."""
    fake = tmp_path / "ghost.wav"
    audio_module.cleanup_chunks([{"path": fake}])
    audio_module.cleanup_chunks([{"path": None}])
    audio_module.cleanup_chunks([])

def test_faster_whisper_decoder_reads_generated_wav(tmp_path: Path):
    """Catch PyAV/Faster-Whisper decoder incompatibilities without loading a model."""
    from faster_whisper.audio import decode_audio

    wav_path = _write_sine_wav(tmp_path / "decoder.wav", duration=1.0)
    samples = decode_audio(str(wav_path), sampling_rate=16000)

    assert samples.ndim == 1
    assert samples.size >= 15000
    assert samples.size <= 17000
