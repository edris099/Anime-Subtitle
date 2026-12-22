# Architecture

AnimeSubtitle separates orchestration, transcription engines, audio processing, subtitle utilities, and the graphical interface.

## Processing flow

```mermaid
flowchart TD
    A[Video file] --> B[FFmpeg audio extraction]
    B --> C[FFprobe duration inspection]
    C --> D[Overlapping WAV chunks]
    D --> E{Selected engine}
    E --> F[Offline Faster-Whisper]
    E --> G[Cloudflare Workers AI Whisper]
    F --> H[Segment validation and review diagnostics]
    G --> I[Timed segment conversion]
    H --> J[Overlap reconciliation]
    I --> J
    J --> K[SRT or WebVTT export]
    K --> L[Output folder]
```

## Main components

| Path | Responsibility |
|---|---|
| `main.py` | Desktop-first application entry point, orchestration, progress callbacks, and output creation. |
| `core/models.py` | Shared segment and transcription data structures. |
| `core/pipeline.py` | Common chunked-engine pipeline. |
| `core/exceptions.py` | Application-specific exceptions. |
| `engines/base.py` | Shared engine interface. |
| `engines/offline.py` | Faster-Whisper lifecycle, decoding, language handling, diagnostics, and overlap reconciliation. |
| `engines/cloudflare.py` | Cloudflare HTTP requests, retry handling, response parsing, and chunk reports. |
| `utils/audio.py` | FFmpeg/FFprobe execution, extraction, chunking, cancellation, and cleanup. |
| `utils/hardware.py` | Windows hardware capability checks and validation of the selected CPU/CUDA compute type. |
| `utils/security.py` | OS keyring credential storage and environment fallback. |
| `subtitle/srt.py` | SRT timestamp formatting, validation, and export. |
| `subtitle/vtt.py` | WebVTT timestamp formatting, validation, and export. |
| `subtitle/alignment.py` | Normalize and align timed subtitle segments. |
| `subtitle/merger.py` | Merge overlapping subtitle collections and reconcile duplicates. |
| `gui/interface.py` | CustomTkinter interface and main-thread event handling. |
| `gui/worker.py` | Background worker and progress/result/error events. |

## Runtime behavior

- FFmpeg and FFprobe are invoked as subprocesses.
- Long audio is processed in overlapping chunks.
- GUI transcription runs in a worker thread.
- Progress and result events return to the GUI thread through a queue.
- Cancellation is checked during audio operations and between chunks.
- Extracted audio and completed chunks are preserved after processing, cancellation, or failure.

## Testing boundaries

Automated tests cover the pipeline and engine behavior with deterministic fixtures and mocked HTTP responses. The test suite also checks WAV decoding with Faster-Whisper's audio decoder. CI does not call Cloudflare live or measure semantic transcription quality across real-world videos.
