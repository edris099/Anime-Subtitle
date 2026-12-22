# Getting started

This guide takes you from a fresh checkout to your first subtitle file.

## 1. Install requirements

- Python 3.11 or newer.
- FFmpeg and FFprobe available on PATH.
- Internet access for the initial offline model download.
- Cloudflare credentials only when using the online engine.

Check FFmpeg in a new terminal:

```text
ffmpeg -version
ffprobe -version
```

Both commands must be found.

## 2. Get the project

```bash
git clone https://github.com/edris099/Anime-Subtitle.git
cd Anime-Subtitle
```

## 3. Create a virtual environment

**Windows PowerShell**

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
```

**Linux**

```bash
python3.11 -m venv .venv
source .venv/bin/activate
```

## 4. Install Python dependencies

```bash
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

PyAV is constrained below version 19 for compatibility with the Faster-Whisper dependency. Do not upgrade it independently without updating and testing Faster-Whisper too.

## 5. Launch the desktop app

Run:

```bash
python main.py
```

The graphical interface opens by default. You can also launch it explicitly with `python main.py --gui`.

Choose a video, select **offline**, leave the language on **auto** for the first run, choose an output folder, and press **Start**.

The default output folder is `outputs/`. Existing SRT files are not overwritten; a new filename is selected.

## 6. Try the CLI

Pass a video path to run directly, or use `--cli` to start the interactive terminal workflow without a video argument:

```bash
python main.py --cli
```

```bash
python main.py "episode.mkv" --engine offline --language auto
```

For all options, run `python main.py --help` or read the [User guide](USER_GUIDE.md).

## 7. Enable online transcription (optional)

Open **Credentials** in the GUI and save your Cloudflare Account ID and API token. Environment variables are also supported. See [Configuration](CONFIGURATION.md).

## 8. Verify your installation

```bash
python -m pytest -q
```

Audio integration tests require FFmpeg and FFprobe. For common setup errors, see [Troubleshooting](TROUBLESHOOTING.md).
