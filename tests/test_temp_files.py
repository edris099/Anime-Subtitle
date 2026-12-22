"""Tests for explicit project temporary-file management."""

from pathlib import Path

import pytest

from core.projects import create_project
from core.temp_files import (
    delete_project_temporary_files,
    list_project_temporary_files,
)


def test_lists_only_regular_files_in_managed_project_directories(tmp_path):
    project = create_project("Temporary files", projects_root=tmp_path / "projects")
    root = Path(project["project_path"])
    audio = root / "audio" / "episode.wav"
    chunk = root / "chunks" / "run_1" / "chunk_000.wav"
    persistent = root / "exports" / "captions.srt"
    audio.write_bytes(b"audio")
    chunk.parent.mkdir(parents=True, exist_ok=True)
    chunk.write_bytes(b"chunk")
    persistent.write_text("subtitle", encoding="utf-8")

    items = list_project_temporary_files(root)
    paths = {item["relative_path"] for item in items}

    assert paths == {"audio/episode.wav", "chunks/run_1/chunk_000.wav"}
    assert next(item["size_bytes"] for item in items if item["relative_path"] == "audio/episode.wav") == 5


def test_deletes_only_selected_files_and_prunes_empty_chunk_directories(tmp_path):
    project = create_project("Delete selected", projects_root=tmp_path / "projects")
    root = Path(project["project_path"])
    selected = root / "chunks" / "run_1" / "chunk_000.wav"
    keep = root / "chunks" / "run_1" / "chunk_001.wav"
    selected.parent.mkdir(parents=True, exist_ok=True)
    selected.write_bytes(b"remove")
    keep.write_bytes(b"keep")

    deleted = delete_project_temporary_files(
        root, ["chunks/run_1/chunk_000.wav"]
    )

    assert deleted == ["chunks/run_1/chunk_000.wav"]
    assert not selected.exists()
    assert keep.read_bytes() == b"keep"
    assert selected.parent.is_dir()


def test_rejects_paths_outside_managed_directories(tmp_path):
    project = create_project("Reject path", projects_root=tmp_path / "projects")
    root = Path(project["project_path"])
    protected = root / "exports" / "captions.srt"
    protected.write_text("keep", encoding="utf-8")

    with pytest.raises(ValueError):
        delete_project_temporary_files(root, ["exports/captions.srt"])
    with pytest.raises(ValueError):
        delete_project_temporary_files(root, ["../outside.txt"])

    assert protected.read_text(encoding="utf-8") == "keep"


def test_rejects_symlinked_temporary_files(tmp_path):
    project = create_project("Symlink safety", projects_root=tmp_path / "projects")
    root = Path(project["project_path"])
    outside = tmp_path / "outside.wav"
    outside.write_bytes(b"outside")
    link = root / "temp" / "outside.wav"
    try:
        link.symlink_to(outside)
    except (OSError, NotImplementedError):
        pytest.skip("Symlinks are unavailable on this platform.")

    assert list_project_temporary_files(root) == []
    with pytest.raises(ValueError):
        delete_project_temporary_files(root, ["temp/outside.wav"])
    assert outside.read_bytes() == b"outside"
