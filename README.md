# Anime-Subtitle

A Python application for generating subtitles from anime and video files using offline Whisper or Cloudflare AI.

## Features

- Audio extraction and chunking with FFmpeg
- Offline transcription with faster-whisper
- Cloudflare AI transcription
- SRT and VTT subtitle export
- Graphical interface

## Setup

1. Install Python and FFmpeg (including ffprobe); ensure both FFmpeg executables are on PATH.
2. Create and activate a virtual environment.
3. Install dependencies: `pip install -r requirements.txt`.
4. For online mode, configure credentials using the settings described in `.env.example`. Never commit real credentials.
5. Run `python main.py`.

Offline models may require an initial download. CPU transcription can be slow.

## Tests

Run `python -m pytest` from the repository root. Audio integration tests require FFmpeg and ffprobe.

## Project layout

- `core/`: pipeline, models and exceptions
- `engines/`: transcription engines
- `gui/`: graphical interface
- `subtitle/`: subtitle processing and export
- `utils/`: audio and utility functions
- `tests/`: automated tests
- `outputs/`: generated files (ignored by Git)
