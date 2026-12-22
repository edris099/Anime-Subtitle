"""Tests for local project management and archive handling."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest

from core.projects import (
    PROJECT_DIRECTORIES,
    backup_subtitle_file,
    create_project,
    create_project_backup,
    export_project_zip,
    list_projects,
    open_project,
    save_project_checkpoint,
    search_projects,
    update_project,
)


def test_create_project_builds_isolated_directory_tree(tmp_path):
    source = tmp_path / "episode.mkv"
    source.write_bytes(b"video")

    project = create_project(
        "My Anime Episode",
        source_media_path=source,
        projects_root=tmp_path / "projects",
    )
    project_dir = Path(project["project_path"])

    assert (project_dir / "project.json").is_file()
    assert project["source_media_path"] == str(source.resolve())
    assert project["status"] == "created"
    for relative in PROJECT_DIRECTORIES:
        assert (project_dir / relative).is_dir()


def test_update_and_checkpoint_preserve_project_identity(tmp_path):
    project = create_project("Episode 1", projects_root=tmp_path)
    project_dir = Path(project["project_path"])

    updated = update_project(
        project_dir,
        settings={"chunk_length": 45, "overlap": 4},
        outputs={"srt": "exports/captions.srt"},
        status="completed",
    )
    checkpoint = save_project_checkpoint(
        project_dir, {"stage": "transcription", "completed_chunks": 3}
    )

    assert updated["id"] == project["id"]
    assert checkpoint["id"] == project["id"]
    assert checkpoint["settings"] == {"chunk_length": 45, "overlap": 4}
    assert checkpoint["outputs"]["srt"] == "exports/captions.srt"
    assert checkpoint["checkpoint"]["completed_chunks"] == 3
    with pytest.raises(ValueError, match="protected"):
        update_project(project_dir, id="replacement")


def test_project_history_searches_name_and_source_path(tmp_path):
    root = tmp_path / "projects"
    media = tmp_path / "renegade.mkv"
    media.write_bytes(b"video")
    create_project("Renegade Immortal", media, root)
    create_project("Another Episode", projects_root=root)

    all_projects = list_projects(root)
    assert len(all_projects) == 2
    assert len(search_projects("renegade", root)) == 1
    assert len(search_projects("renegade.mkv", root)) == 1
    assert search_projects("", root)[0]["updated_at"] >= search_projects("", root)[1]["updated_at"]


def test_subtitle_backup_preserves_previous_file(tmp_path):
    project = create_project("Backup Test", projects_root=tmp_path / "projects")
    subtitle = tmp_path / "captions.srt"
    subtitle.write_text("original", encoding="utf-8")

    backup = backup_subtitle_file(project["project_path"], subtitle)
    subtitle.write_text("edited", encoding="utf-8")

    assert backup.is_file()
    assert backup.read_text(encoding="utf-8") == "original"


def test_project_zip_excludes_temp_and_media_by_default(tmp_path):
    source = tmp_path / "input.mkv"
    source.write_bytes(b"video")
    project = create_project("Zip Test", source, tmp_path / "projects")
    project_dir = Path(project["project_path"])
    (project_dir / "exports" / "captions.srt").write_text("sub", encoding="utf-8")
    (project_dir / "temp" / "cache.bin").write_bytes(b"temp")
    (project_dir / "audio" / "extracted.wav").write_bytes(b"audio")
    (project_dir / "chunks" / "run_1").mkdir(parents=True, exist_ok=True)
    (project_dir / "chunks" / "run_1" / "chunk_000.wav").write_bytes(b"chunk")

    no_media_zip = export_project_zip(
        project_dir, tmp_path / "no_media.zip", include_media=False
    )
    with zipfile.ZipFile(no_media_zip) as archive:
        names = archive.namelist()
    assert any(name.endswith("exports/captions.srt") for name in names)
    assert not any(name.endswith("cache.bin") for name in names)
    assert not any(name.endswith("extracted.wav") for name in names)
    assert not any(name.endswith("chunk_000.wav") for name in names)
    assert not any(name.endswith("input.mkv") for name in names)

    with_media_zip = export_project_zip(
        project_dir, tmp_path / "with_media.zip", include_media=True
    )
    with zipfile.ZipFile(with_media_zip) as archive:
        names = archive.namelist()
    assert any(name.endswith("media/input.mkv") for name in names)


def test_project_snapshot_is_created_without_recursively_archiving_backups(tmp_path):
    project = create_project("Snapshot", projects_root=tmp_path / "projects")
    snapshot = create_project_backup(project["project_path"])
    assert snapshot.is_file()
    with zipfile.ZipFile(snapshot) as archive:
        names = archive.namelist()
    assert any(name.endswith("project.json") for name in names)
    assert not any("/backups/" in name.replace("\\", "/") for name in names)



def test_resume_checkpoint_is_saved_outside_manifest_and_loaded(tmp_path):
    from core.projects import (
        build_resume_fingerprint,
        load_resume_checkpoint,
        resume_checkpoint_matches,
        save_resume_checkpoint,
    )

    media = tmp_path / "episode.mkv"
    media.write_bytes(b"video")
    project = create_project("Resume Test", media, tmp_path / "projects")
    fingerprint = build_resume_fingerprint(media, {"engine": "offline", "chunk": 30})
    checkpoint = {
        "version": 1,
        "fingerprint": fingerprint,
        "total_chunks": 4,
        "completed_chunks": [
            {
                "index": 0,
                "segments": [{"start": 0.0, "end": 1.0, "text": "Hello"}],
                "report": {"language": "en", "language_probability": 0.99},
            }
        ],
    }

    saved = save_resume_checkpoint(project["project_path"], checkpoint)
    assert saved["checkpoint"]["available"] is True
    assert (Path(project["project_path"]) / "checkpoints" / "resume.json").is_file()
    assert "completed_chunks" not in json.loads(
        (Path(project["project_path"]) / "project.json").read_text(encoding="utf-8")
    )["checkpoint"]

    loaded = load_resume_checkpoint(project["project_path"])
    assert loaded == checkpoint | {"updated_at": loaded["updated_at"]}
    assert resume_checkpoint_matches(loaded, fingerprint) is True
    assert resume_checkpoint_matches(loaded, {"different": True}) is False


def test_clear_resume_checkpoint_removes_checkpoint_file(tmp_path):
    from core.projects import save_resume_checkpoint

    media = tmp_path / "episode.mkv"
    media.write_bytes(b"video")
    project = create_project("Clear Resume", media, tmp_path / "projects")
    project_dir = Path(project["project_path"])
    checkpoint_file = project_dir / "checkpoints" / "resume.json"
    checkpoint_file.parent.mkdir(parents=True, exist_ok=True)
    checkpoint_file.write_text("{}", encoding="utf-8")

    saved = save_resume_checkpoint(project_dir, None)
    assert saved["checkpoint"] is None
    assert not checkpoint_file.exists()


def test_resume_fingerprint_changes_when_source_media_changes(tmp_path):
    from core.projects import build_resume_fingerprint

    media = tmp_path / "episode.mkv"
    media.write_bytes(b"first")
    first = build_resume_fingerprint(media, {"model": "small"})
    media.write_bytes(b"second with different size")
    second = build_resume_fingerprint(media, {"model": "small"})
    assert first != second
