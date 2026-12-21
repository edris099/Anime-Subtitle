# Contributing

Thank you for considering a contribution to AnimeSubtitle.

## Before opening a pull request

1. Check existing issues and pull requests for related work.
2. For substantial changes, open an issue first to discuss the behavior.
3. Keep pull requests focused and explain the user-visible effect.

## Development setup

Use Python 3.11 or newer and install FFmpeg/FFprobe. Create and activate a virtual environment, then install:

```bash
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

Run checks before submitting:

```bash
python -m compileall -q .
python -m pytest -q
```

## Contribution expectations

- Preserve Windows and Linux compatibility.
- Keep long-running audio operations cancellable.
- Keep generated media and temporary audio out of Git.
- Add or update tests for changed behavior.
- Do not include Cloudflare credentials, private media, or private logs.
- Keep error messages actionable and avoid silently dropping valid subtitle text.
- Update documentation when CLI options, GUI behavior, settings, or output formats change.

## Pull request checklist

- [ ] The change has a clear purpose and description.
- [ ] Tests were added or updated where appropriate.
- [ ] Python compilation and the test suite pass.
- [ ] Documentation is updated if behavior changed.
- [ ] No secrets, generated media, or unrelated files are included.

## Licensing note

The repository currently has no LICENSE file. Do not assume that contribution grants broad redistribution rights or that the project already has an open-source license. See [Licensing status](docs/LICENSING.md).
