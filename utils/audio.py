"""Audio extraction and chunking utilities powered by FFmpeg/FFprobe.

All FFmpeg-family calls are cancellable: the caller supplies a
``should_cancel`` callable that is polled while the subprocess runs. On
cancellation the partial output is removed and ``OperationCancelledError``
is raised so the GUI's Cancel button actually stops work instead of waiting
for the current invocation to finish.

Stderr/stdout are drained by dedicated reader threads so FFmpeg can never
deadlock on a full pipe buffer, even when it produces heavy diagnostic
output. On Windows the subprocess is spawned with CREATE_NO_WINDOW so no
console flashes while the GUI is running.

KeyboardInterrupt (Ctrl+C) is always propagated unchanged so the CLI can
report exit code 130 and the GUI's main loop keeps its normal behaviour.
"""

from __future__ import annotations

import math
import os
import shutil
import subprocess
import tempfile
import sys
import threading
import time
from pathlib import Path
from typing import Callable

from config import AUDIO_SAMPLE_RATE, OUTPUT_DIR
from core.exceptions import OperationCancelledError

FFMPEG_TIMEOUT_SECONDS = 3600
FFPROBE_TIMEOUT_SECONDS = 60
CANCEL_POLL_INTERVAL_SECONDS = 0.3
TERMINATE_GRACE_SECONDS = 5
READER_JOIN_TIMEOUT_SECONDS = 5


def _require_binary(name: str) -> str:
    resolved = shutil.which(name)
    if resolved is None:
        raise RuntimeError(
            f"{name} was not found on PATH. Install FFmpeg and make sure "
            f"'{name}' is available from the command line."
        )
    return resolved


def _is_cancelled(should_cancel: Callable[[], bool] | None) -> bool:
    if not callable(should_cancel):
        return False
    try:
        return bool(should_cancel())
    except Exception:
        return False


def _creation_flags() -> int:
    """Suppress the console window on Windows when running GUI apps."""
    if sys.platform == "win32":
        return getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return 0


def _kill_process(process: subprocess.Popen) -> None:
    """Terminate a subprocess gracefully, then forcefully if needed."""
    try:
        process.terminate()
    except Exception:
        pass

    try:
        process.wait(timeout=TERMINATE_GRACE_SECONDS)
        return
    except subprocess.TimeoutExpired:
        pass

    try:
        process.kill()
    except Exception:
        pass

    try:
        process.wait(timeout=TERMINATE_GRACE_SECONDS)
    except subprocess.TimeoutExpired:
        pass


def _pump_stream(stream, parts: list[str]) -> None:
    """Read a text stream to EOF, accumulating lines into ``parts``."""
    try:
        for line in iter(stream.readline, ""):
            if line:
                parts.append(line)
    except Exception:
        pass
    finally:
        try:
            stream.close()
        except Exception:
            pass


def _run_cancellable(
    command: list[str],
    *,
    label: str,
    timeout: int,
    should_cancel: Callable[[], bool] | None = None,
    cleanup: Callable[[], None] | None = None,
) -> tuple[int, str, str]:
    """Run an FFmpeg-family command with cancellation and timeout support.

    Returns ``(returncode, stdout, stderr)``. Raises
    ``OperationCancelledError`` if cancelled, ``RuntimeError`` on timeout,
    and lets ``KeyboardInterrupt`` propagate unchanged after killing the
    child process.
    """
    try:
        process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            creationflags=_creation_flags(),
        )
    except OSError as exc:
        raise RuntimeError(f"Could not execute {label}: {exc}") from exc

    stdout_parts: list[str] = []
    stderr_parts: list[str] = []

    stdout_thread = threading.Thread(
        target=_pump_stream,
        args=(process.stdout, stdout_parts),
        daemon=True,
    )
    stderr_thread = threading.Thread(
        target=_pump_stream,
        args=(process.stderr, stderr_parts),
        daemon=True,
    )
    stdout_thread.start()
    stderr_thread.start()

    started_at = time.monotonic()
    cancelled = False
    timed_out = False
    keyboard_interrupted = False

    try:
        while process.poll() is None:
            if _is_cancelled(should_cancel):
                cancelled = True
                break
            if time.monotonic() - started_at > timeout:
                timed_out = True
                break
            time.sleep(CANCEL_POLL_INTERVAL_SECONDS)
    except KeyboardInterrupt:
        # Ctrl+C: kill the child, but propagate KeyboardInterrupt unchanged
        # so the CLI can exit with 130 and the GUI keeps its normal flow.
        keyboard_interrupted = True

    if cancelled or timed_out or keyboard_interrupted:
        _kill_process(process)
        stdout_thread.join(timeout=READER_JOIN_TIMEOUT_SECONDS)
        stderr_thread.join(timeout=READER_JOIN_TIMEOUT_SECONDS)
        if cleanup is not None:
            try:
                cleanup()
            except Exception:
                pass
        if keyboard_interrupted:
            raise KeyboardInterrupt()
        if cancelled:
            raise OperationCancelledError(f"{label} cancelled by user.")
        raise RuntimeError(f"{label} timed out after {timeout}s.")

    stdout_thread.join(timeout=READER_JOIN_TIMEOUT_SECONDS)
    stderr_thread.join(timeout=READER_JOIN_TIMEOUT_SECONDS)

    return process.returncode, "".join(stdout_parts), "".join(stderr_parts)


def _probe_duration(
    audio_path: Path,
    should_cancel: Callable[[], bool] | None = None,
) -> float:
    """Return the duration of an audio file in seconds via FFprobe."""
    ffprobe = _require_binary("ffprobe")
    command = [
        ffprobe,
        "-v", "error",
        "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1",
        str(audio_path),
    ]

    returncode, stdout, stderr = _run_cancellable(
        command,
        label="FFprobe",
        timeout=FFPROBE_TIMEOUT_SECONDS,
        should_cancel=should_cancel,
    )

    if returncode != 0:
        raise RuntimeError(f"FFprobe failed for {audio_path}:\n{stderr}")

    raw = stdout.strip()
    if not raw:
        raise RuntimeError(f"FFprobe returned no duration for {audio_path}.")

    try:
        duration = float(raw)
    except ValueError as exc:
        raise RuntimeError(
            f"FFprobe returned a non-numeric duration: {raw!r}"
        ) from exc

    if not math.isfinite(duration) or duration <= 0:
        raise RuntimeError(f"Invalid audio duration reported: {duration}")

    return duration


def extract_audio(
    video_path: str | Path,
    output_path: str | Path | None = None,
    should_cancel: Callable[[], bool] | None = None,
    audio_stream_index: int | None = None,
) -> Path:
    """Extract mono 16 kHz PCM audio without ever replacing an existing file.

    FFmpeg writes to a unique temporary WAV in the destination directory.
    The completed file is published with a no-overwrite hard link, so a
    cancellation, FFmpeg error, or concurrent job cannot delete/replace a
    user's existing destination.
    """
    video = Path(video_path).expanduser()
    if not video.exists():
        raise FileNotFoundError(f"Video not found: {video}")
    if not video.is_file():
        raise ValueError(f"Selected path is not a file: {video}")
    if video.stat().st_size == 0:
        raise ValueError(f"Media file is empty: {video}")
    if audio_stream_index is not None:
        if isinstance(audio_stream_index, bool) or not isinstance(audio_stream_index, int):
            raise TypeError("audio_stream_index must be an integer or None.")
        if audio_stream_index < 0:
            raise ValueError("audio_stream_index cannot be negative.")

    if output_path is None:
        destination = OUTPUT_DIR / f"{video.stem}_audio_{os.urandom(8).hex()}.wav"
    else:
        destination = Path(output_path).expanduser()

    destination = destination.resolve()
    if destination == video.resolve():
        raise ValueError("Audio output path must not be the source video path.")
    destination.parent.mkdir(parents=True, exist_ok=True)

    # Fail before launching FFmpeg if the caller's destination already exists.
    if destination.exists():
        raise FileExistsError(f"Audio destination already exists: {destination}")

    if _is_cancelled(should_cancel):
        raise OperationCancelledError("Cancelled by user.")

    ffmpeg = _require_binary("ffmpeg")
    fd, temporary_name = tempfile.mkstemp(
        prefix=f".{destination.stem}.",
        suffix=".tmp.wav",
        dir=destination.parent,
    )
    os.close(fd)
    temporary = Path(temporary_name)

    command = [
        ffmpeg,
        "-nostdin",
        "-hide_banner",
        "-loglevel", "error",
        "-y",
        "-i", str(video),
    ]
    if audio_stream_index is not None:
        command.extend(["-map", f"0:{audio_stream_index}"])
    command.extend([
        "-vn",
        "-ac", "1",
        "-ar", str(AUDIO_SAMPLE_RATE),
        "-c:a", "pcm_s16le",
        "-f", "wav",
        str(temporary),
    ])

    try:
        returncode, _, stderr = _run_cancellable(
            command,
            label="FFmpeg",
            timeout=FFMPEG_TIMEOUT_SECONDS,
            should_cancel=should_cancel,
            cleanup=lambda: temporary.unlink(missing_ok=True),
        )

        if returncode != 0:
            raise RuntimeError(
                f"FFmpeg failed while extracting audio from {video.name}:\n"
                f"{stderr.strip() or 'no error output'}"
            )

        if not temporary.is_file() or temporary.stat().st_size == 0:
            raise RuntimeError("FFmpeg produced an empty audio file.")

        # Hard-link creation is atomic and fails rather than replacing a
        # destination that another process created after our first check.
        try:
            os.link(temporary, destination)
        except FileExistsError:
            raise FileExistsError(
                f"Audio destination was created by another process: {destination}"
            ) from None
        except OSError as exc:
            raise RuntimeError(
                "Could not safely publish the extracted audio file. "
                "Use a destination on a filesystem that supports hard links."
            ) from exc

        return destination
    finally:
        temporary.unlink(missing_ok=True)

def split_audio(
    audio_path: str | Path,
    chunk_length: float = 30,
    overlap: float = 3,
    output_dir: str | Path | None = None,
    should_cancel: Callable[[], bool] | None = None,
) -> list[dict[str, object]]:
    """Split a WAV file into overlapping chunks for chunked transcription.

    Parameters
    ----------
    audio_path:
        Source WAV file.
    chunk_length, overlap:
        Chunk duration and overlap in seconds. ``0 <= overlap < chunk_length``.
    output_dir:
        Optional parent directory for the ``<stem>_chunks/`` folder. Defaults
        to ``config.OUTPUT_DIR``. Tests pass ``tmp_path`` so the real outputs
        directory is not polluted.
    should_cancel:
        Polled before each chunk is created. Returning True aborts the split,
        deletes every chunk already produced, and raises
        ``OperationCancelledError``.
    """
    audio = Path(audio_path).expanduser()
    if not audio.exists():
        raise FileNotFoundError(f"Audio file not found: {audio}")
    if not audio.is_file():
        raise ValueError(f"Selected path is not a file: {audio}")
    if audio.stat().st_size == 0:
        raise ValueError(f"Audio file is empty: {audio}")

    try:
        chunk_length = float(chunk_length)
        overlap = float(overlap)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("chunk_length and overlap must be numeric values.") from exc

    if not math.isfinite(chunk_length) or chunk_length <= 0:
        raise ValueError("chunk_length must be a positive finite number.")
    if not math.isfinite(overlap) or overlap < 0:
        raise ValueError("overlap must be a finite non-negative number.")
    if overlap >= chunk_length:
        raise ValueError("overlap must be smaller than chunk_length.")

    if _is_cancelled(should_cancel):
        raise OperationCancelledError("Cancelled by user.")

    duration = _probe_duration(audio, should_cancel=should_cancel)

    if _is_cancelled(should_cancel):
        raise OperationCancelledError("Cancelled by user.")

    ffmpeg = _require_binary("ffmpeg")

    parent = Path(output_dir) if output_dir is not None else OUTPUT_DIR
    parent = parent.expanduser().resolve()
    parent.mkdir(parents=True, exist_ok=True)
    # Every invocation owns a unique directory. Never clear another run's
    # chunks, even when two jobs process files with the same basename.
    chunk_dir = Path(
        tempfile.mkdtemp(prefix=f"{audio.stem}_chunks_", dir=parent)
    )

    step = chunk_length - overlap
    min_tail = min(1.0, chunk_length / 6.0)

    chunks: list[dict[str, object]] = []
    start = 0.0
    index = 0

    def _cleanup_partial() -> None:
        for chunk in chunks:
            path = chunk.get("path")
            if isinstance(path, Path):
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    pass
        try:
            chunk_dir.rmdir()
        except OSError:
            pass

    try:
        while start < duration - 1e-6:
            if _is_cancelled(should_cancel):
                raise OperationCancelledError("Cancelled by user.")

            length = min(chunk_length, duration - start)
            if length <= 0:
                break

            is_last = (start + length) >= duration - 1e-6

            # Merge a negligible final chunk into the previous one. The check
            # is on ``length`` (this chunk's full size), not the new content,
            # which matches the intended "no tiny trailing chunk" behaviour.
            if is_last and chunks and length < min_tail:
                previous = chunks[-1]
                previous_end = float(previous["end"])
                new_end = min(duration, previous_end + length)
                if new_end > previous_end + 1e-6:
                    _encode_chunk(
                        ffmpeg,
                        audio,
                        Path(previous["path"]),
                        float(previous["start"]),
                        new_end - float(previous["start"]),
                        should_cancel=should_cancel,
                    )
                    previous["end"] = round(new_end, 3)
                break

            output_path = chunk_dir / f"chunk_{index:03d}.wav"
            _encode_chunk(
                ffmpeg,
                audio,
                output_path,
                start,
                length,
                should_cancel=should_cancel,
            )

            chunks.append({
                "path": output_path,
                "start": round(start, 3),
                "end": round(start + length, 3),
            })

            index += 1

            # When this chunk already reaches the end of the audio, no
            # further iteration is needed. Without this break, a second
            # redundant chunk would be produced whenever
            # ``duration <= chunk_length`` (the loop would still advance
            # ``start`` by ``step`` and enter another iteration).
            if is_last:
                break

            start += step
    except BaseException:
        _cleanup_partial()
        raise

    if not chunks:
        raise RuntimeError("Audio splitting produced no chunks.")

    return chunks


def _encode_chunk(
    ffmpeg: str,
    source: Path,
    destination: Path,
    start: float,
    length: float,
    *,
    should_cancel: Callable[[], bool] | None = None,
) -> None:
    """Encode one chunk atomically via a temporary file."""
    temp_destination = destination.with_name(destination.name + ".tmp")

    command = [
        ffmpeg,
        "-nostdin",
        "-hide_banner",
        "-loglevel", "error",
        "-y",
        "-ss", f"{start:.3f}",
        "-i", str(source),
        "-t", f"{length:.3f}",
        "-c:a", "pcm_s16le",
        "-f", "wav",
        str(temp_destination),
    ]

    try:
        returncode, _, stderr = _run_cancellable(
            command,
            label="FFmpeg (chunk)",
            timeout=FFMPEG_TIMEOUT_SECONDS,
            should_cancel=should_cancel,
            cleanup=lambda: temp_destination.unlink(missing_ok=True),
        )

        if returncode != 0:
            temp_destination.unlink(missing_ok=True)
            raise RuntimeError(
                f"FFmpeg failed to create chunk at {start:.3f}s:\n"
                f"{stderr.strip() or 'no error output'}"
            )

        if not temp_destination.exists() or temp_destination.stat().st_size == 0:
            temp_destination.unlink(missing_ok=True)
            raise RuntimeError(f"FFmpeg produced an empty chunk at {start:.3f}s.")

        temp_destination.replace(destination)
    except BaseException:
        temp_destination.unlink(missing_ok=True)
        raise


def cleanup_chunks(chunks: list[dict[str, object]]) -> None:
    """Delete chunk files created by ``split_audio`` and remove the now-empty
    chunks directory. Never raises.
    """
    dirs: set[Path] = set()
    for chunk in chunks:
        path = chunk.get("path")
        if isinstance(path, Path):
            try:
                path.unlink(missing_ok=True)
                dirs.add(path.parent)
            except OSError:
                pass

    # Best-effort removal of the directory itself. It only succeeds when
    # nothing else is left inside it; any stray file causes rmdir to fail
    # harmlessly.
    for directory in dirs:
        try:
            directory.rmdir()
        except OSError:
            pass