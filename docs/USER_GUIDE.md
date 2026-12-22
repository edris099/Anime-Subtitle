# User guide

## Desktop interface

Launch the desktop interface (the default):

```bash
python main.py
```

The explicit `python main.py --gui` form is also supported. To use the terminal workflow without passing a video path, run `python main.py --cli`.

| Control | Description |
|---|---|
| Video | Select the source video. |
| Engine | `offline` (Faster-Whisper) or `cloudflare`. |
| Language | Automatic detection or a supported offline language. Disabled for Cloudflare. |
| Model | Offline model size: `tiny`, `base`, `small`, `medium`, or `large-v3`. |
| Chunk / Overlap | Chunk duration and shared audio at adjacent chunk boundaries, in seconds. |
| Output | Destination folder for the SRT file. |
| Start / Cancel | Start the job or request cancellation. |
| Credentials | Configure Cloudflare credentials. |
| Log | Show application log output. |

The Results panel displays engine, language, segment count, output path, and recognized segments. Offline quality markers identify captions that may deserve manual review; they do not prove that a caption is incorrect.

## Choosing an engine

### Offline — Faster-Whisper

Runs transcription on your computer. Current selectable language codes:

- `auto` — detect the language.
- `zh` — Chinese.
- `ja` — Japanese.
- `en` — English.
- `fa` — Persian.

Model sizes: `tiny`, `base`, `small`, `medium`, `large-v3`. The default is `small`. Larger models usually require more storage, memory, and processing time.

### Online — Cloudflare Workers AI

Uses Cloudflare's hosted Whisper endpoint. It requires an internet connection and valid credentials. The current adapter uses automatic language detection; manual language selection is not supported by this endpoint integration.

## CLI examples

Basic offline transcription:

```bash
python main.py "episode.mkv" --engine offline
```

Choose language and model:

```bash
python main.py "episode.mkv" --engine offline --language ja --model medium
```

Add a vocabulary prompt:

```bash
python main.py "episode.mkv" --engine offline --prompt "Character names: ..."
```

Set chunk settings and output folder:

```bash
python main.py "episode.mkv" --engine offline --chunk-length 30 --overlap 3 --output-dir "./subtitles"
```

Cloudflare:

```bash
python main.py "episode.mkv" --engine cloudflare
```

Show help:

```bash
python main.py --help
```

## Chunk length and overlap

The defaults are 30 seconds per chunk and 3 seconds of overlap.

- Longer chunks mean fewer processing calls but require more memory per chunk.
- Shorter chunks can be easier to retry but increase boundary and processing overhead.
- Overlap gives adjacent chunks shared audio context and can reduce words being cut at boundaries.
- Overlap must be non-negative and smaller than the chunk length.

Start with the defaults and adjust only when necessary.

## Output files

The main video workflow exports an SRT file under `outputs/` by default, or under the directory specified by `--output-dir`.

The subtitle package also provides a WebVTT writer. The current CLI workflow exports SRT; it does not automatically create both formats.

## Review before publishing

Speech recognition can mishear names, music, sound effects, quiet speech, overlapping voices, and accents. Check the generated subtitles against the source audio before publication.
