# Configuration reference

Most defaults work without changes.

## Environment variables

The application reads a `.env` file from the repository root when configuration is imported. Environment variables already set in the process take precedence.

| Variable | Default | Purpose |
|---|---|---|
| `WHISPER_MODEL` | `small` | Default offline model. |
| `AUDIO_SAMPLE_RATE` | `16000` | Extracted WAV sample rate in Hz. |
| `CHUNK_LENGTH_SECONDS` | `30` | Default chunk duration. |
| `OVERLAP_SECONDS` | `3` | Default overlap between adjacent chunks. |
| `GUI_THEME` | `dark` | CustomTkinter appearance mode. |
| `GUI_APPEARANCE` | `blue` | CustomTkinter built-in color theme. |
| `CLOUDFLARE_ACCOUNT_ID` | — | Account identifier for the online engine. |
| `CLOUDFLARE_API_TOKEN` | — | API token for the online engine. |

The variable names are listed in [.env.example](../.env.example). Keep a real `.env` file local; it is excluded from Git.

## Offline hardware selection

The processing device and compute type are selected explicitly in the GUI. The application queries the installed CTranslate2 runtime for supported compute types before processing. It does not silently switch devices or precision.

Typical compute types include:

- CPU: `int8`, `int8_float32`, `float32`.
- CUDA: `float16`, `int8_float16`, `int8`, `float32`.

The exact choices depend on the installed runtime and hardware. CUDA requires a compatible NVIDIA GPU and the appropriate CUDA/cuDNN libraries.

## Cloudflare credentials

The GUI's **Credentials** dialog is the recommended setup path.

- Credentials are stored through Python's `keyring` package.
- Windows uses the Windows Credential Manager backend when available.
- Environment variables are used as a fallback for credential fields missing from the keyring.
- Keyring values take precedence field by field.

If no usable Windows credential manager backend is available, set `CLOUDFLARE_ACCOUNT_ID` and `CLOUDFLARE_API_TOKEN` in the local environment.

Never commit or paste real credentials into source files, logs, screenshots, or commits.

## Chunk settings

- `CHUNK_LENGTH_SECONDS` must be finite and greater than zero.
- `OVERLAP_SECONDS` must be finite, non-negative, and smaller than the chunk length.
- Both settings are editable directly in the GUI.

## Paths

- Generated audio, chunks, logs, and subtitles are placed under `outputs/` by default.
- Use the GUI Output field to choose another destination for SRT or WebVTT subtitles.
- Extracted audio and completed chunks are preserved after processing, cancellation, or failure. Review temporary files before manually deleting them.
- The repository's `.gitignore` excludes generated files and local environment configuration.

## Dependency compatibility

The current requirements constrain PyAV to `>=18.1.1,<19` for compatibility with the current Faster-Whisper dependency. Upgrade the pair together and run the complete test suite before changing this constraint.
