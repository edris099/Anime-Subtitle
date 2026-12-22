"""Safe inventory and explicit deletion of project temporary files."""

from __future__ import annotations

from pathlib import Path
from typing import Iterable

_MANAGED_DIRS = ("audio", "chunks", "temp")


def list_project_temporary_files(project_path: str | Path) -> list[dict[str, object]]:
    """List regular files under the project's managed temporary directories."""
    root = Path(project_path).expanduser().resolve()
    if not (root / "project.json").is_file():
        raise ValueError("The selected directory is not an AnimeSubtitle project.")

    items: list[dict[str, object]] = []
    for name in _MANAGED_DIRS:
        directory = root / name
        if not directory.is_dir() or directory.is_symlink():
            continue
        for path in directory.rglob("*"):
            if path.is_symlink() or not path.is_file():
                continue
            resolved = path.resolve()
            try:
                relative = resolved.relative_to(root)
            except ValueError:
                continue
            if relative.parts[0] not in _MANAGED_DIRS:
                continue
            try:
                size = resolved.stat().st_size
            except OSError:
                continue
            items.append({"relative_path": relative.as_posix(), "size_bytes": size})
    items.sort(key=lambda item: str(item["relative_path"]).casefold())
    return items


def delete_project_temporary_files(
    project_path: str | Path,
    relative_paths: Iterable[str],
) -> list[str]:
    """Delete only explicitly selected regular files inside managed directories.

    Directories are never recursively deleted. Empty chunk folders are removed
    only after their selected files have been deleted.
    """
    root = Path(project_path).expanduser().resolve()
    if not (root / "project.json").is_file():
        raise ValueError("The selected directory is not an AnimeSubtitle project.")

    requested = list(relative_paths)
    if not requested:
        return []
    if any(not isinstance(item, str) or not item.strip() for item in requested):
        raise ValueError("Every selected temporary file must have a relative path.")

    deleted: list[str] = []
    for raw in requested:
        relative = Path(raw)
        if relative.is_absolute() or ".." in relative.parts:
            raise ValueError("Temporary file path is outside the project.")
        if not relative.parts or relative.parts[0] not in _MANAGED_DIRS:
            raise ValueError("Only project audio, chunks, and temp files can be deleted.")

        target = root / relative
        if target.is_symlink():
            raise ValueError("Symbolic links cannot be deleted through temporary-file management.")
        resolved = target.resolve()
        try:
            resolved_relative = resolved.relative_to(root)
        except ValueError as exc:
            raise ValueError("Temporary file path is outside the project.") from exc
        if not resolved_relative.parts or resolved_relative.parts[0] not in _MANAGED_DIRS:
            raise ValueError("Resolved path is not inside a managed temporary directory.")
        if not resolved.is_file():
            continue
        resolved.unlink()
        deleted.append(relative.as_posix())

        parent = resolved.parent
        while parent != root and parent != root / relative.parts[0]:
            try:
                parent.rmdir()
            except OSError:
                break
            parent = parent.parent

    return deleted
