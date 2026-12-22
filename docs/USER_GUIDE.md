# User guide

## Desktop interface

Launch AnimeSubtitle from PowerShell:

```powershell
python main.py
```

Create or open a local project before starting transcription. Each project has its own exports, temporary work folders, transcripts, translations, reports, and backups. Project metadata and processing history are stored locally under the user's application data folder. Source media is referenced by path and is not copied into the project unless you explicitly include it in a ZIP export.

Video and audio files use the same chunked transcription pipeline. Audio-only files are converted to the internal WAV format by FFmpeg before chunking; the source file is not modified. FFprobe inspects the selected media and supplies the metadata and audio-track list shown in the GUI. Before processing, the app checks available space on the project drive. If free space is below a conservative estimate based on source-file size plus a working reserve, it asks whether to continue. This estimate is advisory and cannot guarantee the exact temporary space required.

| Control | Description |
|---|---|
| Project | Create, open, or select a recent local project before processing. |
| New project | Create an independent project folder and metadata file. |
| Open / Recent | Open an existing project or select from recent local projects. |
| Project ZIP | Export the current project's data; including source media is optional. |
| Temp files | Review retained audio intermediates and chunks for the active project; delete the listed files only after explicit confirmation. Unavailable while a processing task is running. |
| Media file | Select a video or an MP3, WAV, or FLAC audio file. |
| Audio track | Choose one of the detected audio streams. The default is the first detected audio track. |
| Media details | Review duration, container format, video dimensions, and the number of audio and subtitle tracks. |
| Embedded subtitle | Choose an internal subtitle track. Text tracks are extracted directly; PGS image tracks can be converted with optional OCR. |
| PGS OCR language | Use the track language tag or enter a code such as `eng`, `jpn`, or `fas`. |
| Import SRT / VTT | Load an external timed subtitle into the results panel. |
| Shift / Apply offset | Move all cue start/end times by the entered signed number of seconds. |
| Save synchronized subtitle | Export the loaded and synchronized cues as SRT or WebVTT. |
| Edit / translate cues | Edit one cue at a time while preserving original text and timecodes. |
| Import translation TXT | Apply a translated UTF-8 TXT file with exactly one non-empty line per cue. |
| Engine | Choose Offline (Faster-Whisper) or Cloudflare. |
| Language | Automatic detection, Chinese, Japanese, English, or Persian for Offline. |
| Model | Select `tiny`, `base`, `small`, `medium`, or `large-v3`. |
| Models… | Open the read-only model inventory to review installation/health, disk usage, per-model hardware compatibility, a recommendation, and approximate quality/speed/download/RAM estimates. It does not download or repair models. You can remove a non-active installed model from its row after a confirmation prompt; the currently selected offline model cannot be removed. |
| Processing device | Select CPU or CUDA for Offline. |
| Compute type | Select the numeric precision/quantization mode used by CTranslate2. |
| Chunk / Overlap | Set chunk duration and shared audio at adjacent chunk boundaries. |
| Output | Choose the destination folder for subtitle exports. The default is the active project's exports folder. |
| Start / Cancel | Start the job or request cancellation. |
| Test Cloudflare | Test endpoint reachability and credentials before processing. The probe sends an empty body, not the selected media. |
| Cloud retries / timeouts | Configure transient retry count (default five) and separate connection/read timeouts in seconds. |
| Credentials | Configure Cloudflare credentials. |
| Log | Show application log output. |

Use **Test Cloudflare** before a cloud job to verify endpoint access and credentials. The check sends an empty request body and does not upload the selected audio/video. A successful check confirms endpoint access, not the quality of a future transcription.

The Results panel displays the engine, selected device and compute type, recognized language, segment count, output path, and recognized segments. Offline quality markers identify captions that may deserve manual review; they do not prove that a caption is incorrect.

## Offline — Faster-Whisper

Offline transcription runs on the selected local device.

### Language

Choose one of five modes:

- **Auto** — Whisper detects the language.
- **Chinese** — `zh`.
- **Japanese** — `ja`.
- **English** — `en`.
- **Persian** — `fa`.

### Model

All current model sizes remain selectable: `tiny`, `base`, `small`, `medium`, and `large-v3`. Larger models generally require more memory and processing time. A missing model is never downloaded automatically. Press **Download model** or choose **Start** to receive a clear prompt; the download begins only after you confirm. If you decline, no download occurs and you can select the Cloudflare engine instead. Downloads run in the background. The app checks for non-empty `model.bin`, required Whisper metadata in parseable `config.json`, and a parseable `tokenizer.json` before allowing offline processing. Open **Models…** to compare the known model sizes. It reports approximate quality, relative speed, download size and RAM estimates, checks each healthy installed model against the selected CPU/CUDA runtime and detected memory, and recommends the highest-quality installed model whose compatibility is confirmed. If GPU memory cannot be detected, CUDA compatibility is marked unknown rather than assumed. All comparison figures are estimates, not benchmark results or guarantees. Listing and comparison are read-only; the separate Remove action requires confirmation. If more than one healthy compatible model is installed and you have not manually selected a model, pressing **Start** gives you 60 seconds to choose one. If you do not choose, the app selects the highest-quality installed compatible model; it never downloads a model as part of this selection. A model explicitly selected in the current session or saved project is respected. In **Models…**, use **Remove** beside an installed model to remove it; the app asks for confirmation and protects the currently selected offline model. To replace a damaged model, remove it from the inventory, then use **Download model** and confirm the new download.

### Processing device

- **CPU** — suitable for the current Intel laptop; `int8` is the recommended starting compute type.
- **CUDA** — uses a compatible NVIDIA GPU through CTranslate2. It requires the appropriate NVIDIA driver and CUDA/cuDNN runtime.
- The application checks whether the installed runtime supports the selected device and compute type.
- The application never silently changes CUDA to CPU, or changes the selected precision. An unsupported choice produces a warning and the job does not start.

### Compute type

The available compute types depend on the selected device and the installed CTranslate2 runtime. Typical choices include `int8`, `int8_float32`, `float32`, `float16`, and `int8_float16`. The app checks the actual runtime capabilities before starting.

## Online — Cloudflare Workers AI

Cloudflare's hosted Whisper endpoint processes uploaded audio chunks. It requires an internet connection and valid credentials. This integration performs automatic language detection; manual language selection does not apply.

Audio chunks are sent to Cloudflare for processing. Do not use this engine for media you do not want to transmit to an external service. The retry count and connect/read timeouts are configurable in the settings panel. After transient failures exhaust the retry limit or the connection is lost, the app checks for the selected local model and automatically switches to Offline if that model is installed and valid. The app announces the switch. If no compatible local model is available, processing stops with an explicit error; no model is downloaded. Once Offline fallback begins, the app does not switch back to Cloudflare automatically when connectivity returns.

## Chunk length and overlap

### راهنمای فارسی Chunk و Overlap

- Chunk مدت هر قطعهٔ صوتی به ثانیه است. قطعهٔ بزرگ‌تر ممکن است حافظهٔ بیشتری مصرف کند؛ قطعهٔ کوچک‌تر تعداد درخواست‌ها و سربار پردازش را افزایش می‌دهد.
- Overlap مدت صوت مشترک دو قطعهٔ مجاور به ثانیه است. هم‌پوشانی می‌تواند قطع شدن کلمات در مرز قطعه‌ها را کاهش دهد، اما پردازش بیشتری نیاز دارد.
- نقطهٔ شروع پیشنهادی ۳۰ ثانیه برای Chunk و ۳ ثانیه برای Overlap است. مقدار Overlap باید نامنفی و کمتر از Chunk باشد.
- برای مشاهدهٔ توضیح در برنامه، دکمهٔ ? کنار این دو ورودی را انتخاب کنید.


The defaults are 30 seconds per chunk and 3 seconds of overlap.

- Longer chunks mean fewer processing calls but may require more memory per chunk.
- Shorter chunks can be easier to retry but increase boundary and processing overhead.
- Overlap gives adjacent chunks shared audio context and can reduce words being cut at boundaries.
- Overlap must be non-negative and smaller than the chunk length.

Both values remain directly editable in the GUI.

## Output files

The transcription workflow accepts video files and MP3, WAV, or FLAC audio files. Choose SRT, WebVTT, TXT, or a combination in the GUI. SRT and WebVTT include timing; TXT contains only transcript text.

For a file with multiple audio streams, use **Audio track** to select the stream. Each choice includes FFprobe's global stream index and, when available, the language, track title, and codec. The chosen stream is passed explicitly to FFmpeg; the default is the first detected stream.

For embedded subtitles, **Embedded subtitle** lists the stream index, language, title, and codec. Select a text-based track and press **Extract subtitle** to save it under the selected output folder. SubRip, ASS/SSA, WebVTT, and MOV_TEXT are supported by the direct extraction mapping. PGS image tracks can be converted to SRT with the optional OCR dependency: install it with `python -m pip install -r requirements-ocr.txt`, select the PGS stream, and check the language in **PGS OCR language** (for example `eng`, `jpn`, or `fas`). FFmpeg extracts only the chosen stream, then RapidOCR reads the image cues and keeps their presentation timestamps. The OCR job runs in a background worker and supports cancellation. Its extracted SUP and recognized intermediate SRT are retained under the active project's `temp/` folder (or the selected output folder when no project is active), including after cancellation or failure, and can be removed through **Temp files** for a project. The first run may download OCR model files. The app does not silently guess a language when the track metadata is missing; enter it manually. After conversion, the SRT is automatically loaded into the Results panel, where it can be reviewed and opened in **Edit / translate cues**. OCR text can contain errors, so proofread the SRT before using it. Other bitmap formats are not yet supported by this OCR path.

Use **Import SRT / VTT** to load an external timed subtitle. Enter a signed offset in seconds: positive values move cues later, negative values move them earlier. **Apply offset** shifts all cue timestamps together; cues that would finish before time zero are removed. Press **Save synchronized subtitle** to write the result as SRT or WebVTT without changing the imported source file.

Use **Edit / translate cues** to move through subtitle cues, compare the original transcript with the working text, and correct or translate each cue. Enable the translation option to save the translated cue set separately from the original under the active project's `translations/` folder. Use **Import translation TXT** when a translated text file is available: it must contain exactly one non-empty physical line per cue, in the same order. CRLF, LF, and CR line endings are supported. Blank internal lines and cue-count mismatches are rejected so translations cannot silently shift onto the wrong cues. The imported source text and timecodes are retained; a translated SRT is saved separately.

## Local project storage

Projects are kept under the Windows local application data folder, at AnimeSubtitle/Projects. The project manifest records its identity, settings, status, outputs, checkpoint metadata, and recent history. Previous subtitle files can be backed up before replacement. Project ZIP export excludes temporary files and internal backups; the original source media is included only after you confirm that choice. Extracted audio and chunk files remain on disk after processing, cancellation, or failure. For project-based runs, they are stored under that project's `audio/` and `chunks/` folders; standalone runs use the configured application output folder. They are not automatically deleted. Use **Temp files** in the project header to review and delete the active project's audio, chunks, and `temp/` files. The dialog lists the files and total size; deletion is a separate, confirmed action and is blocked while transcription or PGS OCR is running. Project media, transcripts, exports, backups, and resume checkpoints are not part of this cleanup.

Resume checkpoints are stored separately from the project manifest under `checkpoints/resume.json`. Each successfully completed chunk saves its timed transcript and engine report. When you press **Start** again after cancellation, interruption, or a partial failure, the app checks that the source file and transcription settings still match, then asks whether to resume. Completed chunks are skipped and remaining chunks are processed again. The chunk that was active when processing stopped is retried in full; continuation inside an individual chunk is not supported.

## Quality report and duplicate suggestions

After transcription and before export, a review window shows the complete transcript, the proposed output paths, an advisory quality score from 0 to 100, a rating band, and counts of high-, medium-, and low-severity findings. Approve the review to write the selected subtitle formats. Choose **Do not export** to leave the files unwritten; the transcript stays available for editing, and completed audio chunks remain checkpointed so export can be retried without repeating recognition. Checks include invalid or extreme cue timing, unusually high reading speed, repeated-word runs, unusual punctuation, control characters, and available engine signals such as low average log probability, high no-speech probability, or high compression ratio.

The score is heuristic. It is not a measurement of semantic correctness, translation accuracy, or guaranteed recognition quality. Approval is an explicit user decision; it does not mean the subtitles are verified as correct. Some engines do not return confidence metadata for individual cues; when that information is unavailable, the report says so and uses text/timing checks only.

Potential duplicate cues are listed with their cue numbers, text-similarity estimate, and a suggested cue to keep. This is a review aid only: the application does not automatically delete, merge, or rewrite subtitle cues.

## Review before relying on results

Speech recognition can mishear names, music, sound effects, quiet speech, overlapping voices, and accents. Check the generated subtitles against the source audio.
