# GitHub repository profile and settings

This file is the presentation checklist for the repository. The values below are grounded in the current project features. Apply them in **GitHub → Settings → General → About** and the feature settings.

## About section

**Suggested Description** — copy into the Description field:

> Generate anime and video subtitles with offline Faster-Whisper or Cloudflare Workers AI. Includes a desktop GUI, CLI, chunked audio processing, and SRT/WebVTT utilities.

**Website:**

The repository currently reports GitHub Pages enabled and deployed at `https://edris099.github.io/Anime-Subtitle/`. Confirm the URL loads before keeping it in the About section.

**Suggested Topics:**

```text
anime
subtitle-generator
speech-to-text
automatic-speech-recognition
faster-whisper
whisper
cloudflare-workers-ai
ffmpeg
python
customtkinter
srt
webvtt
offline-transcription
multilingual
persian
```

Remove any topic that becomes inaccurate as the implementation changes.

## Repository feature settings

The repository metadata currently reports:

| Feature | Current state | Recommendation |
|---|---:|---|
| Issues | Enabled | Keep enabled; issue templates are provided. |
| Projects | Enabled | Keep if you plan to manage the roadmap there. |
| Wiki | Enabled | Optional. Documentation now lives in `docs/`; disable Wiki if you do not want two documentation locations. |
| GitHub Pages | Enabled | Keep enabled; verify the published site after documentation changes. |
| Discussions | Disabled | Optional; enable for community Q&A separate from bug reports. |
| Downloads | Disabled | Keep disabled; use GitHub Releases when versioned builds exist. |
| Pull requests | Enabled | Keep enabled for contributions. |

## Recommended presentation

- Keep README as the repository landing page.
- Use `assets/brand/banner.svg` as the README banner.
- Use `assets/brand/icon.svg` as the social-preview image after reviewing it in GitHub's social preview settings.
- Keep maintained documentation in `docs/`.
- Use the included issue and pull request templates.
- Publish GitHub Releases only for tested, versioned builds.
- Add a website URL only after publishing a real site.

## Manual GitHub UI actions

The connected GitHub tools in this session can update repository files and read repository metadata, but they do not expose write actions for About metadata, topics, repository feature toggles, GitHub Pages, Wiki, or Discussions.

Open [Repository Settings → General](https://github.com/edris099/Anime-Subtitle/settings) to set the Description and Topics and review feature toggles.\n\nThe site deployment is already configured. Use [Settings → Pages](https://github.com/edris099/Anime-Subtitle/settings/pages) only when changing the publishing source or troubleshooting a failed deployment.
