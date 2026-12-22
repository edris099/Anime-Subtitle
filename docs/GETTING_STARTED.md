# Getting started (Windows)

This guide covers a local Windows installation and the first subtitle export.

## Requirements

- Windows 10 or Windows 11.
- Python 3.11 or newer.
- FFmpeg and FFprobe available on PATH.
- Internet access for the initial offline model download.
- Cloudflare credentials only when using the online engine.
- A compatible NVIDIA GPU and CUDA/cuDNN runtime only when selecting CUDA in Offline settings.

## 1. Create a virtual environment

Open PowerShell in the project folder:

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
```

## 2. Install dependencies

```powershell
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

PyAV is constrained below version 19 for compatibility with the current Faster-Whisper dependency. Do not upgrade it independently without updating and testing Faster-Whisper too.

## 3. Verify FFmpeg

```powershell
ffmpeg -version
ffprobe -version
```

Both commands must be found.

## 4. Launch AnimeSubtitle

```powershell
python main.py
```

The graphical interface opens automatically. Choose a video, select Offline or Cloudflare, configure the settings, and press **Start**.

The default output folder is `outputs/`. Select SRT or WebVTT in the GUI. Existing subtitle files are not overwritten; a new filename is selected. Extracted audio and completed chunks are preserved for review.

## 5. Configure Cloudflare (optional)

Open **Credentials** in the GUI and save your Cloudflare Account ID and API Token. Environment variables in a local `.env` file are also supported. See [Configuration](CONFIGURATION.md).

## 6. Run the tests

```powershell
python -m pip install -r requirements-dev.txt
python -m pytest -q
```

For common setup errors, see [Troubleshooting](TROUBLESHOOTING.md).
