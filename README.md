<p align="center">
  <img src="assets/brand/banner.svg" alt="AnimeSubtitle — video audio to timestamped subtitles" width="100%">
</p>

<p align="center">
  <a href="https://github.com/edris099/Anime-Subtitle/actions/workflows/tests.yml"><img src="https://github.com/edris099/Anime-Subtitle/actions/workflows/tests.yml/badge.svg?branch=main" alt="CI status"></a>
  <img src="https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white" alt="Python 3.11+">
  <img src="https://img.shields.io/badge/Platforms-Windows%20%7C%20Linux-64748b" alt="Windows and Linux">
  <img src="https://img.shields.io/badge/Engines-Faster--Whisper%20%7C%20Cloudflare-7c3aed" alt="Transcription engines">
  <img src="https://img.shields.io/badge/Formats-SRT%20%7C%20WebVTT-0f766e" alt="Subtitle formats">
</p>

<p align="center">
  <strong>Generate timestamped subtitles from anime and video.</strong><br>
  Choose local Faster-Whisper or Cloudflare Workers AI, then review and export your subtitles.
</p>

<p align="center">
  <a href="#quick-start">Quick start</a> ·
  <a href="docs/USER_GUIDE.md">User guide</a> ·
  <a href="docs/CONFIGURATION.md">Configuration</a> ·
  <a href="docs/TROUBLESHOOTING.md">Troubleshooting</a> ·
  <a href="CONTRIBUTING.md">Contributing</a>
</p>

---

## What is AnimeSubtitle?

AnimeSubtitle is a Python desktop and command-line application that extracts audio from video, splits long tracks into overlapping chunks, and creates timed subtitles.

| Engine | Processing | Language mode | Best fit |
|---|---|---|---|
| **Offline — Faster-Whisper** | Your computer | Auto or supported language | Local transcription |
| **Online — Cloudflare Workers AI** | Cloudflare | Automatic detection | Hosted Whisper transcription |

The application's current selectable offline languages are **Chinese, Japanese, English, and Persian**.

## Features

- **Video audio extraction** — FFmpeg creates mono 16 kHz WAV audio.
- **Long-video processing** — split audio into overlapping chunks.
- **Offline transcription** — Faster-Whisper with selectable model sizes.
- **Cloud transcription** — Cloudflare Workers AI Whisper adapter.
- **Quality diagnostics** — suspicious offline segments can be flagged for review.
- **Overlap reconciliation** — reduce duplicate captions around chunk boundaries.
- **SRT export** — create a timed SubRip file from a video.
- **WebVTT utility** — export timed segments through the subtitle module.
- **Desktop GUI** — select video, engine, model, language, chunk settings, and output folder.
- **CLI** — run repeatable transcription jobs from a terminal.
- **Progress and cancellation** — monitor work and cancel long-running audio operations.

## Quick start

### Requirements

- Python **3.11 or newer**
- FFmpeg and FFprobe available on your system PATH
- Internet access for the initial offline model download
- Cloudflare credentials only when using the online engine

Check FFmpeg installation in a new terminal:

```text
ffmpeg -version
ffprobe -version
```

### Install

**Windows — PowerShell**

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

**Linux**

```bash
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

### Launch the desktop app

Run the project without arguments:

```bash
python main.py
```

The desktop interface opens by default. The explicit `--gui` option is also supported:

```bash
python main.py --gui
```

Choose a video, select an engine, keep language on **auto** for the first run, choose an output folder, and press **Start**.

## Command-line usage

The CLI remains available. Pass a video path to run a job directly, or use `--cli` to enter the interactive terminal workflow:

```bash
python main.py --cli
```

Offline transcription:

```bash
python main.py "episode.mkv" --engine offline --language auto
```

Choose a model and language:

```bash
python main.py "episode.mkv" --engine offline --model medium --language ja
```

Cloudflare Workers AI:

```bash
python main.py "episode.mkv" --engine cloudflare
```

Change chunk settings and destination:

```bash
python main.py "episode.mkv" --engine offline --chunk-length 30 --overlap 3 --output-dir "./subtitles"
```

### CLI options

| Option | Purpose | Default |
|---|---|---|
| `video` | Source video path | Prompted if `--cli` is used without a path |
| `--gui` | Launch desktop interface | Default when no video path is provided |
| `--cli` | Force interactive command-line workflow | Off |
| `--engine` | `offline` or `cloudflare` | Interactive choice |
| `--model` | `tiny`, `base`, `small`, `medium`, `large-v3` | `small` |
| `--language` | `auto`, `zh`, `ja`, `en`, `fa` | `auto` |
| `--prompt` | Vocabulary/context prompt for offline mode | None |
| `--chunk-length` | Chunk duration in seconds | `30` |
| `--overlap` | Adjacent chunk overlap in seconds | `3` |
| `--output-dir` | SRT destination folder | `outputs/` |

Cloudflare mode uses automatic language detection. The offline model and manual language selection do not apply to that engine.

## Language support

| Language | Code | Offline selection |
|---|---:|---:|
| Chinese | `zh` | Yes |
| Japanese | `ja` | Yes |
| English | `en` | Yes |
| Persian | `fa` | Yes |

This table describes the application's current selectable options, not the full language capability of the underlying Whisper models.

## Cloudflare setup

Cloudflare credentials are required only for the online engine.

1. Open the GUI and select **Credentials**.
2. Enter your Cloudflare Account ID and an API token with the required Workers AI permissions.
3. Save the values. The application uses the operating system credential manager when available.

Environment variables are supported as a fallback. See [Configuration](docs/CONFIGURATION.md) and [.env.example](.env.example).

**Never commit a real API token or account secret.**

## Project structure

```text
Anime-Subtitle/
├── assets/brand/       # Project banner and icon
├── core/               # Models, exceptions, and transcription pipeline
├── docs/               # Setup, usage, configuration, and troubleshooting
├── engines/            # Offline and Cloudflare engines
├── gui/                # CustomTkinter interface and worker
├── subtitle/           # SRT, WebVTT, alignment, and merging
├── tests/              # Unit and integration tests
├── utils/              # Audio, credentials, and logging
├── outputs/            # Generated audio, chunks, logs, and subtitles
├── main.py             # CLI and processing orchestration
└── requirements.txt
```

## Tests

Run the suite from the repository root:

```bash
python -m pytest -q
```

GitHub Actions compiles the Python files and runs the test suite on **Ubuntu and Windows**. Tests cover audio processing, Faster-Whisper audio decoding, subtitle utilities, Cloudflare HTTP behavior with mocked responses, the processing pipeline, and GUI worker events.

CI does not make a live Cloudflare API request or measure recognition quality on every video. Test a real transcription with your own media and credentials before relying on the result.

## Documentation

The repository also includes a responsive documentation landing page in [docs/index.html](docs/index.html). It can be published as a website after GitHub Pages is enabled; see the [GitHub settings checklist](docs/GITHUB_PROFILE.md).\n\n- [Getting started](docs/GETTING_STARTED.md)
- [User guide](docs/USER_GUIDE.md)
- [Configuration reference](docs/CONFIGURATION.md)
- [Architecture](docs/ARCHITECTURE.md)
- [Troubleshooting](docs/TROUBLESHOOTING.md)
- [Roadmap](docs/ROADMAP.md)
- [Licensing status](docs/LICENSING.md)
- [GitHub About and settings checklist](docs/GITHUB_PROFILE.md)
- [Owner actions before release](docs/OWNER_ACTIONS.md)

## Project status

AnimeSubtitle is under active development. Interfaces and behavior may change. Review generated subtitles before publishing or treating them as a definitive transcript.

## Contributing and support

Bug reports and feature ideas are welcome. Read [CONTRIBUTING.md](CONTRIBUTING.md) before opening a pull request. For help, see [SUPPORT.md](SUPPORT.md).

---

<p align="center">Built with Python, Faster-Whisper, FFmpeg, and Cloudflare Workers AI.</p>
