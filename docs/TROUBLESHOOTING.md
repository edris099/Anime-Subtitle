# Troubleshooting

## FFmpeg or FFprobe was not found

Install FFmpeg and add its executable directory to PATH. Open a new PowerShell window and verify:

```powershell
ffmpeg -version
ffprobe -version
```

Both programs are required.

## Audio file not found

Check that the source video exists, the output folder is writable, and FFmpeg completed extraction. Review the first FFmpeg error in the application log.

## Faster-Whisper model download or initialization fails

Model downloads require explicit permission. If the selected model is not cached, allow the download when prompted or make the model available locally. Check network access and disk space. Valid model choices are `tiny`, `base`, `small`, `medium`, and `large-v3`.

For dependency or decoding errors, reinstall from `requirements.txt` inside the active virtual environment. The current setup requires PyAV below version 19.

## CUDA is unavailable

CUDA requires a compatible NVIDIA GPU, an appropriate NVIDIA driver, and compatible CUDA/cuDNN runtime libraries. Current Faster-Whisper/CTranslate2 releases require cuBLAS for CUDA 12 and cuDNN 9.

The current Intel UHD 620 graphics in the target laptop is not an NVIDIA CUDA device. Select CPU for that machine. The application will not automatically switch a CUDA selection to CPU.

## The selected compute type is unsupported

Compute types depend on the selected device and CTranslate2 runtime. Choose one of the types listed by the application warning. The application does not automatically change the precision.

## Cloudflare credentials are missing

Open **Credentials** in the GUI and save both Account ID and API Token. Alternatively, set `CLOUDFLARE_ACCOUNT_ID` and `CLOUDFLARE_API_TOKEN` in your local `.env` file.

Verify that the token is valid and has the required Workers AI permissions. Never include the token in a log or screenshot.

## Cloudflare returns 401 or 403

The service rejected the credentials or permissions. Verify Account ID, token validity, and Workers AI access.

## Cloudflare returns 429

The API is rate-limiting requests. Try again later or use smaller chunks. Avoid repeated retry loops.

## Cloudflare returns 5xx or a connection error

Check the network connection and Cloudflare service availability. The adapter retries selected transient errors, but persistent failures still need to be resolved.

## Transcription quality is poor

Recognition depends on language, audio clarity, music, noise, overlapping voices, compression, accents, and the selected model.

1. Compare automatic detection with the correct language option.
2. Try a larger offline model if your hardware can handle it.
3. Keep overlap enabled to preserve context at chunk boundaries.
4. Review names and short dialogue against the source audio.
5. Use an offline vocabulary prompt for character names or domain-specific terms.

Cloudflare mode currently uses automatic language detection only.

## Some chunks failed but an SRT was generated

Inspect the warning summary and log. Failed chunks may leave gaps. A successfully written SRT does not mean every audio chunk was transcribed.

## GUI cannot start

Activate the virtual environment and run:

```powershell
python main.py
```

If the error persists, reinstall dependencies and copy the full traceback from the terminal.

## Tests fail

Install FFmpeg and FFprobe, activate the virtual environment, install development dependencies, then run:

```powershell
python -m compileall -q .
python -m pytest -q
```
