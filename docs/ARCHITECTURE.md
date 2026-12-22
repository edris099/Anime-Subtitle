# Architecture

AnimeSubtitle separates orchestration, transcription engines, audio processing, subtitle utilities, and the graphical interface.

## Processing flow

```mermaid
flowchart TD
    A[Video or audio file] --> B[FFprobe media and stream inspection]
    B --> C[Optional embedded text subtitle extraction]
    P[External SRT / WebVTT] --> Q[Subtitle parser]
    Q --> R[Global timeline offset]
    R --> K
    S[Translated TXT] --> T[Strict cue-count mapping]
    T --> U[Separate translation SRT]
    V[Per-cue editor] --> W[Edited or translated cues]
    W --> U
    B --> D[FFmpeg selected audio stream extraction]
    D --> E[Overlapping WAV chunks]
    E --> F{Selected ASR engine}
    F --> G[Offline Faster-Whisper]
    F --> H[Cloudflare Workers AI Whisper]
    G --> I[Segment validation and review diagnostics]
    H --> I
    I --> J[Overlap reconciliation]
    J --> J1[Pre-export transcript and quality review]
    J1 --> J2{User approves export?}
    J2 -->|No| J3[Keep transcript and chunk checkpoint]
    J2 -->|Yes| K{Selected export formats}
    K --> L[SRT]
    K --> M[WebVTT]
    K --> N[Plain UTF-8 TXT from raw transcript]
    L --> O[Output folder]
    M --> O
    N --> O
```

## Main components

| Path | Responsibility |
|---|---|
| `main.py` | Desktop-first application entry point, orchestration, progress callbacks, and output creation. |
| `core/models.py` | Shared segment and transcription data structures. |
| `core/pipeline.py` | Common chunked-engine pipeline. |
| `core/projects.py` | Local project lifecycle, metadata, history, checkpoints, subtitle backups, and ZIP export. |
| `core/temp_files.py` | Safe inventory and explicitly confirmed deletion of project audio, chunk, and temp files. |
| `core/exceptions.py` | Application-specific exceptions. |
| `engines/base.py` | Shared engine interface. |
| `engines/offline.py` | Faster-Whisper lifecycle, decoding, language handling, diagnostics, and overlap reconciliation. |
| `engines/cloudflare.py` | Cloudflare connectivity probe (empty payload), HTTP requests, retry handling, response parsing, and chunk reports. |
| `utils/audio.py` | FFmpeg execution, selected-stream audio extraction, chunking, cancellation, and cleanup. |
| `utils/media.py` | FFprobe container, duration, video, audio, and subtitle-stream inspection; safe extraction of text-based subtitles and optional PGS-to-SRT OCR orchestration. |
| `utils/hardware.py` | Windows CPU/CUDA capability checks, approximate per-model resource profiles, compatibility assessment, recommendation among healthy installed models, and conservative project-drive free-space preflight. |
| `utils/model_manager.py` | Local-only Faster-Whisper cache lookup, minimal model-file validation, and explicit-consent model download. |
| `utils/security.py` | OS keyring credential storage and environment fallback. |
| `subtitle/srt.py` | SRT timestamp formatting, validation, and export. |
| `subtitle/vtt.py` | WebVTT timestamp formatting, validation, and export. |
| `subtitle/importers.py` | UTF-8 SRT/WebVTT parsing into validated timed segment mappings. |
| `subtitle/editor.py` | Safe per-cue text editing and one-line-per-cue translation mapping while preserving timecodes. |
| `subtitle/quality.py` | Explainable heuristic quality scoring, text/timing diagnostics, and non-destructive duplicate suggestions. |
| `subtitle/alignment.py` | Normalize and align timed subtitle segments and apply global timeline offsets. |
| `subtitle/merger.py` | Merge overlapping subtitle collections and reconcile duplicates. |
| `gui/interface.py` | CustomTkinter interface, Cloudflare connection-test control, project controls, and main-thread event handling. |
| `gui/temp_files.py` | Project-scoped temporary-file inventory and confirmed cleanup dialog. |
| `gui/worker.py` | Background worker and progress/result/error events. |

## Runtime behavior

- FFmpeg and FFprobe are invoked as subprocesses.
- FFprobe reports media metadata and global stream indexes; the selected audio stream is passed to FFmpeg through an explicit map. PGS extraction likewise maps the exact global subtitle stream to a SUP file retained with the OCR intermediate SRT under the active project's temp/ folder.
- Optional PGS OCR is delegated to the pgsrip RapidOCR backend in a cancellable background subprocess; the output is atomically published only after a non-empty SRT is produced, then parsed into the same editable subtitle session as external SRT/VTT imports.
- Direct audio input and video audio extraction both normalize to mono 16 kHz PCM WAV before chunking.
- Long audio is processed in overlapping chunks.
- GUI transcription runs in a worker thread. Faster-Whisper model lookup is local-only; a missing model is rejected before inference, and the GUI starts a background download only after the user confirms. Model downloads are not cancellable once started, so application shutdown waits for the download to finish.\n- Current model validation checks non-empty `model.bin`, parseable `config.json` with required Whisper metadata, and parseable `tokenizer.json`. The read-only inventory reports installed model health and disk usage, estimates quality/speed/download/RAM, checks approximate CPU/CUDA resource compatibility, and recommends the highest-quality healthy installed model with confirmed compatibility. These profile figures are estimates, not runtime benchmarks. If multiple installed models are confirmed compatible and the user has not explicitly chosen one, the GUI waits 60 seconds after Start for a manual choice, then selects the highest-quality compatible installed model without downloading anything. Confirmed removal of inactive cached model repositories is implemented with strict Hugging Face cache-path checks; the currently selected offline model is protected. Checksum verification and one-step repair/re-download remain outstanding.
- Each transcription run is associated with a local project. Project manifests store settings, output locations, status, and bounded history entries.
- Successful chunk transcripts/reports are atomically persisted to a separate resume file. The checkpoint fingerprint binds recovery to the source file metadata and processing settings; completed chunks are skipped on subsequent runs.
- Progress, pre-export review requests, and result events return to the GUI thread through a queue. The worker waits for explicit approval before writing subtitle exports; declining keeps completed chunk checkpoints for an export retry.
- Cancellation is checked during audio operations and between chunks.
- Project runs store extracted audio and chunks under the active project's `audio/` and `chunks/` folders, independent of the selected export folder. PGS OCR SUP/SRT intermediates are retained under the project's `temp/` folder. Standalone runs retain the application output-folder behavior. Files remain after processing, cancellation, and failure. The project UI lists retained files and total size; cleanup deletes only listed regular files under `audio/`, `chunks/`, and `temp/` after explicit confirmation and is blocked while a processing worker is active.

## Testing boundaries

Automated tests cover the pipeline and engine behavior with deterministic fixtures and mocked HTTP responses. The test suite also checks WAV decoding with Faster-Whisper's audio decoder. CI does not call Cloudflare live or measure semantic transcription quality across real-world videos.
