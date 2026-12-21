# AnimeSubtitle

A Python application for generating subtitles from anime and video files using local Faster-Whisper or Cloudflare Workers AI.

## Features

- Audio extraction and overlapping chunking with FFmpeg.
- Offline Faster-Whisper transcription with language detection and quality diagnostics.
- Cloudflare Workers AI Whisper transcription.
- SRT and WebVTT export, timestamp alignment, and subtitle merging.
- CustomTkinter GUI and command-line interface.
- Cancellation, progress reporting, logging, and automated tests.

## Requirements

- Python 3.11 or newer.
- FFmpeg and FFprobe available on PATH.
- For offline mode, enough RAM and disk space for the selected Whisper model.
- For online mode, Cloudflare Workers AI credentials.

PyAV is constrained to the 18.x series because the currently published Faster-Whisper 1.2.1 package passes an argument removed in PyAV 19. Revisit this constraint after upgrading Faster-Whisper to a compatible release.

## Setup

1. Install Python and FFmpeg. Confirm that ffmpeg and ffprobe are available from a terminal.
2. Create and activate a virtual environment.
3. Install dependencies: python -m pip install -r requirements.txt
4. Configure Cloudflare credentials through the application's credentials dialog or supported environment variables. Never commit real credentials.
5. Launch the GUI: python main.py --gui

CLI examples:

    python main.py "episode.mkv" --engine offline --language auto
    python main.py "episode.mkv" --engine cloudflare

## Language support

Offline mode currently exposes Chinese (zh), Japanese (ja), English (en), and Persian (fa). Automatic detection is available with --language auto. Cloudflare mode uses automatic language detection.

## Tests

Run python -m pytest -q from the repository root. Audio integration tests require FFmpeg and FFprobe. GitHub Actions runs the suite on pushes and pull requests to main.

## Project layout

- core/: models, exceptions, and transcription pipeline.
- engines/: offline and Cloudflare transcription engines.
- gui/: graphical interface and background worker.
- subtitle/: alignment, merging, SRT, and VTT export.
- utils/: audio processing and logging.
- tests/: automated tests.
- outputs/: generated files (ignored by Git).
