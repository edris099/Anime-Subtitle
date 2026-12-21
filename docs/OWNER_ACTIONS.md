# Owner actions before a stable release

This checklist contains decisions and verification steps that cannot safely be completed by an automated repository edit.

## 1. Choose and approve a software license

The repository currently has no root `LICENSE` file. Do not add an MIT, Apache-2.0, GPL, or other license without the copyright holder's explicit choice.

1. Decide whether the project should allow commercial use, modification, redistribution, and sublicensing.
2. Review any third-party code, fonts, icons, documentation assets, and model-related terms.
3. Choose a license with advice appropriate to your intended distribution.
4. Add the exact, unmodified license text as `LICENSE`.
5. Update `docs/LICENSING.md` and README to match.

Until then, do not advertise the repository as open source or imply that public visibility grants reuse permission.

## 2. Run clean-machine tests on Windows

These checks require a real Windows machine with FFmpeg installed:

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements-dev.txt
python -m compileall -q .
python -m pytest -q
python main.py --help
python main.py --gui
```

Test both Offline and Cloudflare modes with a short video you are allowed to process. Confirm that cancellation leaves no partial output and that an existing audio file is never overwritten.

## 3. Verify Cloudflare privacy and credentials

Cloudflare mode transmits audio chunks to the configured Cloudflare Workers AI endpoint. Before release:

- Add a clear consent/privacy notice to the GUI and user guide.
- Confirm the current Cloudflare service terms, retention, and data-processing terms for your account.
- Rotate any token that may have been exposed outside the local keyring or environment.
- Test credential save, read, delete, and fallback behavior on the target Windows account.

Never commit `.env`, API tokens, account credentials, or real media samples containing private speech.

## 4. Verify actual transcription quality

Automated unit tests do not establish recognition quality. Prepare a small, legally usable evaluation set with ground-truth transcripts for Chinese, Japanese, English, and Persian. Measure word/character error rate separately by language and engine; review subtitle timing and punctuation manually.

## 5. Packaging and release

Before creating a public stable release:

- Decide supported Python versions and operating systems.
- Build and test a Windows installer on a clean Windows account.
- Confirm FFmpeg installation/discovery and model download behavior.
- Document disk space, RAM, model size, and first-run network requirements.
- Tag a version only after CI and real-media smoke tests pass.

## What this maintenance branch does not claim

No real Whisper model benchmark, live Cloudflare request, Windows GUI smoke test, installer build, or legal license review is performed by editing repository files. These require the project owner or a suitable test environment.
