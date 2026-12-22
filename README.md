# AnimeSubtitle

A personal Windows desktop application that generates and exports subtitles from anime, video, and audio files.

## Main workflow

1. Select a video or an audio file (MP3, WAV, or FLAC).
2. Review FFprobe media details and choose an audio track when the file contains multiple tracks.
3. Create or open a local project.
4. Choose **Offline** or **Cloudflare** processing.
5. For Offline, select the Whisper model, language, processing device, and compute type.
6. Adjust chunk length and overlap when needed (defaults: 30 s / 3 s); use the `?` help control for bilingual guidance.
7. Choose one or more output formats: SRT, WebVTT (VTT), and plain-text TXT.
8. Start processing and review the generated subtitle segments.
9. Import an external SRT/WebVTT subtitle when needed, synchronize it with a signed offset, and save the synchronized file.

## Available features

- Windows desktop GUI (running `python main.py` opens the application).
- Local model inventory showing installed/not-installed status, basic file-health validation, disk usage, per-model hardware compatibility, an installed-model recommendation, and approximate quality/speed/download/RAM comparison figures. Estimates are advisory; inventory never downloads or repairs models. Removing a non-active model requires explicit confirmation; the currently selected offline model is protected.
- Offline Faster-Whisper with selectable model sizes: `tiny`, `base`, `small`, `medium`, and `large-v3`. Missing models are never downloaded implicitly; use **Download model** and confirm the prompt before any model download starts.
- Explicit Offline device selection: CPU or NVIDIA CUDA. The app does not switch devices automatically.
- Explicit compute type selection. Unsupported device/precision combinations are reported before processing.
- Offline language selection: automatic detection, Chinese, Japanese, English, or Persian.
- A **Test Cloudflare** action checks endpoint reachability and credentials before processing using an empty request body; no user audio is uploaded by the test.
- Online Cloudflare Workers AI Whisper with configurable retry count (default: five retries) and connection/read timeouts. After exhausted transient failures or connection loss, processing continues with the selected compatible local model when installed; the app never downloads a model or switches back online automatically.
- FFmpeg audio extraction and configurable overlapping chunks.
- Direct audio-file input for MP3, WAV, and FLAC, alongside common video containers.
- FFprobe inspection of duration, container, video properties, and audio tracks.
- Explicit audio-stream selection for multi-track media; the chosen global stream index is mapped into FFmpeg.
- Selectable SRT, WebVTT, and plain UTF-8 TXT exports.
- Raw engine segments are retained separately from normalized timed subtitle segments.
- FFprobe inspection of duration, container, video properties, audio streams, and embedded subtitle streams.
- Selection of an audio stream in multi-track media and extraction of embedded text-based subtitle tracks.
- Optional PGS bitmap subtitle OCR to editable SRT, with a selectable language and background processing; the generated SRT is loaded directly into Results for editing and translation.
- External SRT/WebVTT import, global timestamp shifting, and synchronized SRT/WebVTT save.
- Cue-by-cue text editing, separate translated subtitle files, and plain-text translation import with strict cue-count alignment.
- Progress reporting, cancellation, logs, overlap reconciliation, and quality-review diagnostics.
- Pre-export review dialog with the full transcript, quality findings, and explicit approval before subtitle files are written.
- Heuristic subtitle-quality score with timing/text/available ASR-signal checks and non-destructive near-duplicate suggestions.
- Per-project chunk checkpoints: after cancellation, interruption, or a partial chunk failure, completed chunks can be skipped on the next run when the source file and processing settings still match.
- Local independent projects with metadata, recent history, per-project exports, subtitle backups, and ZIP export.

## Windows requirements

- Windows 10/11.
- Python 3.11 or newer.
- FFmpeg and FFprobe available on PATH.
- Optional PGS OCR: install `requirements-ocr.txt` for the RapidOCR backend; no separate OCR executable is required.
- Internet access for the first offline model download and for Cloudflare processing.
- Cloudflare credentials only when using the online engine.
- NVIDIA GPU plus a compatible CUDA/cuDNN runtime only when selecting CUDA.

## Install

Open PowerShell in the project directory:

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

Check FFmpeg:

```powershell
ffmpeg -version
ffprobe -version
```

Optional PGS image-subtitle OCR support:

```powershell
python -m pip install -r requirements-ocr.txt
```

The first OCR run may download its language model. Select the track language in the **PGS OCR language** field (for example `eng`, `jpn`, or `fas`). OCR output must be proofread; recognition errors are possible. PGS conversion runs in the background and can be cancelled.

## Run

```powershell
python main.py
```

The desktop interface opens. Create or open a local project first; then select the processing engine, adjust the settings, choose output formats, and press **Start**.

## Offline device and compute type

- **CPU / int8** is the recommended starting point for the current Intel laptop.
- **CUDA** is available only when CTranslate2 detects a compatible NVIDIA GPU and CUDA runtime.
- The application does not silently change the selected device or compute type. An unavailable selection produces a warning and prevents the job from starting.
- Before processing, the app checks free space on the project drive and warns if the estimated working reserve may be insufficient; the estimate is conservative and the user can cancel or continue. Higher-resource models may show an advisory warning. **Models…** compares estimated quality, relative speed, download size and RAM, and recommends the highest-quality installed model confirmed compatible with the selected CPU/CUDA resources. If multiple compatible models are installed and no model is manually chosen, Start waits up to 60 seconds for a manual choice, then selects the highest-quality compatible installed model. No model is downloaded by this automatic selection. Figures are estimates, not measured guarantees; the inventory itself is read-only.

CUDA execution with current Faster-Whisper/CTranslate2 versions requires compatible NVIDIA libraries, including cuBLAS for CUDA 12 and cuDNN 9. See the [Faster-Whisper requirements](https://github.com/SYSTRAN/faster-whisper#requirements).

## Cloudflare credentials

Open **Credentials** in the GUI and enter the Cloudflare Account ID and API Token. Credentials are stored in the Windows credential manager when available. A local `.env` file is supported as a fallback.

Never commit `.env`, account IDs, API tokens, private videos, or audio files.

## Local projects

Use **New project**, **Open**, or **Recent** in the application header. Project folders are created under the Windows local application data folder in AnimeSubtitle/Projects. Each project has independent exports and local metadata. **Project ZIP** exports persistent working files; temporary chunks and internal backups are excluded. The original source media is included only when you confirm it.

## Output and temporary files

- Select SRT, WebVTT, TXT, or any combination in the GUI. SRT is enabled by default.
- SRT and WebVTT contain normalized, timestamped subtitle cues.
- TXT contains only the original engine transcript text, without cue numbers or timestamps.
- Existing exports are not overwritten; a numbered filename is selected when needed.
- The output folder can be changed in the GUI.
- Project runs store extracted audio and chunk files under the project's `audio/` and `chunks/` folders and retain them after processing, cancellation, and failure. PGS OCR intermediates are retained under `temp/`. Use **Temp files** to review and delete the active project's retained intermediates; deletion requires explicit confirmation and is unavailable while a worker is running. Standalone runs retain intermediates in the application output folder.
- The media picker includes video formats and MP3, WAV, and FLAC audio files.
- Embedded SubRip, ASS/SSA, WebVTT, and MOV_TEXT subtitle tracks can be extracted; bitmap subtitle tracks are identified but require OCR for text conversion.
- External subtitle files can be shifted by a signed number of seconds and saved as SRT or WebVTT.
- When multiple audio tracks are present, choose a track by its stream index, language, title, and codec. The default uses the first detected audio track.

## Tests

Install development dependencies and run:

```powershell
python -m pip install -r requirements-dev.txt
python -m compileall -q .
python -m pytest -q
```

Tests do not measure real-world transcription accuracy or make live Cloudflare requests. Review the generated subtitles against the source audio.

## Internal documentation

- [Getting started](docs/GETTING_STARTED.md)
- [User guide](docs/USER_GUIDE.md)
- [Configuration](docs/CONFIGURATION.md)
- [Architecture](docs/ARCHITECTURE.md)
- [Troubleshooting](docs/TROUBLESHOOTING.md)
