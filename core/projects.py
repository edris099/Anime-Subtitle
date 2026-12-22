"""Local project lifecycle, metadata, history, backups, and ZIP export."""

from __future__ import annotations

import json
import os
import re
import tempfile
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from shutil import copy2
from typing import Any, Mapping

PROJECT_FILENAME = "project.json"
PROJECT_SCHEMA_VERSION = 1

PROJECT_DIRECTORIES = (
    "media",
    "audio",
    "chunks",
    "transcripts/raw",
    "transcripts/edited",
    "translations",
    "exports",
    "reports",
    "temp",
    "checkpoints",
    "backups/subtitles",
    "backups/snapshots",
)

_PROTECTED_FIELDS = {"id", "schema_version", "created_at", "project_path"}


def default_projects_root() -> Path:
    """Return a per-user local project directory on Windows."""
    local_app_data = os.getenv("LOCALAPPDATA")
    if local_app_data:
        base = Path(local_app_data)
    else:
        base = Path.home() / "AppData" / "Local"
    return base / "AnimeSubtitle" / "Projects"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _safe_slug(value: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9_-]+", "-", value.strip()).strip("-_")
    return slug[:48] or "project"


def _manifest_path(project_path: str | Path) -> Path:
    path = Path(project_path).expanduser().resolve()
    if path.is_file():
        if path.name != PROJECT_FILENAME:
            raise ValueError(f"Expected a {PROJECT_FILENAME} file or project folder.")
        return path
    return path / PROJECT_FILENAME


def _write_manifest(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary_name = tempfile.mkstemp(
        prefix=".project_",
        suffix=".json.tmp",
        dir=path.parent,
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as file:
            json.dump(payload, file, ensure_ascii=False, indent=2)
            file.write("\n")
            file.flush()
            os.fsync(file.fileno())
        os.replace(temporary, path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def _public_project(project_dir: Path, manifest: dict[str, Any]) -> dict[str, Any]:
    result = dict(manifest)
    result["project_path"] = str(project_dir)
    return result


def create_project(
    name: str,
    source_media_path: str | Path | None = None,
    projects_root: str | Path | None = None,
) -> dict[str, Any]:
    """Create an independent local project and its standard directory tree."""
    if not isinstance(name, str) or not name.strip():
        raise ValueError("Project name cannot be empty.")
    if len(name.strip()) > 120:
        raise ValueError("Project name cannot exceed 120 characters.")

    source_path: str | None = None
    if source_media_path is not None and str(source_media_path).strip():
        media = Path(source_media_path).expanduser().resolve()
        if not media.is_file():
            raise FileNotFoundError(f"Source media file not found: {media}")
        source_path = str(media)

    root = Path(projects_root) if projects_root is not None else default_projects_root()
    root = root.expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)

    project_id = str(uuid.uuid4())
    project_dir = root / f"{_safe_slug(name)}_{project_id[:8]}"
    project_dir.mkdir(parents=False, exist_ok=False)
    for relative in PROJECT_DIRECTORIES:
        (project_dir / relative).mkdir(parents=True, exist_ok=True)

    now = _now()
    manifest: dict[str, Any] = {
        "schema_version": PROJECT_SCHEMA_VERSION,
        "id": project_id,
        "name": name.strip(),
        "created_at": now,
        "updated_at": now,
        "app_version": "0.1.0",
        "source_media_path": source_path,
        "status": "created",
        "settings": {},
        "outputs": {},
        "checkpoint": None,
        "history": [],
    }

    try:
        _write_manifest(project_dir / PROJECT_FILENAME, manifest)
    except BaseException:
        # The directory is new and contains no user data yet.
        for child in sorted(project_dir.rglob("*"), reverse=True):
            if child.is_file():
                child.unlink(missing_ok=True)
            elif child.is_dir():
                try:
                    child.rmdir()
                except OSError:
                    pass
        try:
            project_dir.rmdir()
        except OSError:
            pass
        raise

    return _public_project(project_dir, manifest)


def open_project(project_path: str | Path) -> dict[str, Any]:
    """Load and validate a project's local manifest."""
    manifest_file = _manifest_path(project_path)
    if not manifest_file.is_file():
        raise FileNotFoundError(f"Project manifest not found: {manifest_file}")

    try:
        payload = json.loads(manifest_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Could not read project manifest: {exc}") from exc

    if not isinstance(payload, dict):
        raise ValueError("Project manifest must contain a JSON object.")
    if payload.get("schema_version") != PROJECT_SCHEMA_VERSION:
        raise ValueError(
            f"Unsupported project schema version: {payload.get('schema_version')!r}."
        )
    for required in ("id", "name", "created_at", "updated_at"):
        if not isinstance(payload.get(required), str) or not payload[required]:
            raise ValueError(f"Project manifest is missing a valid '{required}' field.")

    return _public_project(manifest_file.parent, payload)


def update_project(
    project_path: str | Path,
    changes: Mapping[str, Any] | None = None,
    **fields: Any,
) -> dict[str, Any]:
    """Atomically update project metadata while preserving creation identity."""
    project = open_project(project_path)
    project_dir = Path(project["project_path"])
    manifest_file = project_dir / PROJECT_FILENAME
    manifest = {
        key: value for key, value in project.items() if key != "project_path"
    }

    merged_changes: dict[str, Any] = {}
    if changes is not None:
        if not isinstance(changes, Mapping):
            raise TypeError("Project changes must be a mapping.")
        merged_changes.update(changes)
    merged_changes.update(fields)

    protected = _PROTECTED_FIELDS.intersection(merged_changes)
    if protected:
        raise ValueError(
            "Cannot update protected project fields: " + ", ".join(sorted(protected))
        )

    for key, value in merged_changes.items():
        if key in {"settings", "outputs"} and isinstance(value, Mapping):
            current = manifest.get(key)
            current = current if isinstance(current, dict) else {}
            manifest[key] = {**current, **dict(value)}
        else:
            manifest[key] = value

    manifest["updated_at"] = _now()
    _write_manifest(manifest_file, manifest)
    return _public_project(project_dir, manifest)


def save_project_checkpoint(
    project_path: str | Path,
    checkpoint: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Persist the last safe processing location and status for recovery."""
    if checkpoint is not None and not isinstance(checkpoint, Mapping):
        raise TypeError("Checkpoint must be a mapping or None.")
    return update_project(
        project_path,
        checkpoint=dict(checkpoint) if checkpoint is not None else None,
    )


def list_projects(projects_root: str | Path | None = None) -> list[dict[str, Any]]:
    """List valid projects newest-first; invalid folders are ignored."""
    root = Path(projects_root) if projects_root is not None else default_projects_root()
    root = root.expanduser().resolve()
    if not root.is_dir():
        return []

    projects: list[dict[str, Any]] = []
    for child in root.iterdir():
        if not child.is_dir() or not (child / PROJECT_FILENAME).is_file():
            continue
        try:
            projects.append(open_project(child))
        except (OSError, ValueError):
            continue
    projects.sort(key=lambda item: item.get("updated_at", ""), reverse=True)
    return projects


def search_projects(
    query: str,
    projects_root: str | Path | None = None,
) -> list[dict[str, Any]]:
    """Search project names and recorded source media paths case-insensitively."""
    normalized = str(query or "").strip().casefold()
    projects = list_projects(projects_root)
    if not normalized:
        return projects
    return [
        item for item in projects
        if normalized in str(item.get("name", "")).casefold()
        or normalized in str(item.get("source_media_path") or "").casefold()
    ]


def backup_subtitle_file(
    project_path: str | Path,
    subtitle_path: str | Path,
) -> Path:
    """Keep a timestamped copy of a subtitle before an editing operation."""
    project = open_project(project_path)
    source = Path(subtitle_path).expanduser().resolve()
    if not source.is_file():
        raise FileNotFoundError(f"Subtitle file not found: {source}")

    backup_dir = Path(project["project_path"]) / "backups" / "subtitles"
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S_%fZ")
    destination = backup_dir / f"{source.stem}_{stamp}{source.suffix}"
    copy2(source, destination)
    return destination


def export_project_zip(
    project_path: str | Path,
    destination: str | Path,
    *,
    include_media: bool = False,
) -> Path:
    """Export project files to ZIP; source media is included only by choice."""
    project = open_project(project_path)
    project_dir = Path(project["project_path"])
    output = Path(destination).expanduser().resolve()
    if output.suffix.lower() != ".zip":
        raise ValueError("Project archive path must end with .zip.")
    output.parent.mkdir(parents=True, exist_ok=True)

    manifest_source = project.get("source_media_path")
    source_media = Path(manifest_source).expanduser() if manifest_source else None
    if include_media and source_media is not None and not source_media.is_file():
        raise FileNotFoundError(f"Source media file not found: {source_media}")

    fd, temp_name = tempfile.mkstemp(prefix=".project_export_", suffix=".zip", dir=output.parent)
    os.close(fd)
    temporary = Path(temp_name)
    archive_prefix = project_dir.name

    try:
        with zipfile.ZipFile(
            temporary, mode="w", compression=zipfile.ZIP_DEFLATED, compresslevel=6
        ) as archive:
            for path in project_dir.rglob("*"):
                if not path.is_file():
                    continue
                relative = path.relative_to(project_dir)
                if relative.parts[0] in {"temp", "audio", "chunks", "backups"}:
                    continue
                if path.resolve() == output or path.resolve() == temporary:
                    continue
                archive.write(path, Path(archive_prefix) / relative)

            if include_media and source_media is not None:
                try:
                    source_media.resolve().relative_to(project_dir)
                    media_is_internal = True
                except ValueError:
                    media_is_internal = False
                if not media_is_internal:
                    archive.write(
                        source_media,
                        Path(archive_prefix) / "media" / source_media.name,
                    )

        os.replace(temporary, output)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
    return output


def create_project_backup(project_path: str | Path) -> Path:
    """Create a ZIP snapshot of the project's persistent working data."""
    project = open_project(project_path)
    backup_dir = Path(project["project_path"]) / "backups" / "snapshots"
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    destination = backup_dir / f"{_safe_slug(project['name'])}_{stamp}.zip"
    return export_project_zip(project["project_path"], destination, include_media=False)



def build_resume_fingerprint(
    media_path: str | Path,
    settings: Mapping[str, Any],
) -> dict[str, Any]:
    """Bind a resume checkpoint to the exact source file and ASR settings."""
    source = Path(media_path).expanduser().resolve()
    if not source.is_file():
        raise FileNotFoundError(f"Media file not found: {source}")
    stat = source.stat()
    return {
        "media_path": str(source),
        "media_size": stat.st_size,
        "media_mtime_ns": stat.st_mtime_ns,
        "settings": dict(settings),
    }


def resume_checkpoint_matches(
    checkpoint: Mapping[str, Any] | None,
    fingerprint: Mapping[str, Any],
) -> bool:
    """Return whether a stored checkpoint belongs to this file/settings pair."""
    if not isinstance(checkpoint, Mapping):
        return False
    stored = checkpoint.get("fingerprint")
    return isinstance(stored, Mapping) and dict(stored) == dict(fingerprint)


def save_resume_checkpoint(
    project_path: str | Path,
    checkpoint: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Atomically persist chunk results separately from the project manifest."""
    project = open_project(project_path)
    project_dir = Path(project["project_path"])
    checkpoint_file = project_dir / "checkpoints" / "resume.json"

    if checkpoint is None:
        checkpoint_file.unlink(missing_ok=True)
        return update_project(project_dir, checkpoint=None)

    if not isinstance(checkpoint, Mapping):
        raise TypeError("Resume checkpoint must be a mapping or None.")
    records = checkpoint.get("completed_chunks")
    fingerprint = checkpoint.get("fingerprint")
    total_chunks = checkpoint.get("total_chunks")
    if not isinstance(records, list):
        raise ValueError("Resume checkpoint must contain a completed_chunks list.")
    if not isinstance(fingerprint, Mapping):
        raise ValueError("Resume checkpoint must contain a fingerprint object.")
    if isinstance(total_chunks, bool) or not isinstance(total_chunks, int) or total_chunks < 1:
        raise ValueError("Resume checkpoint must contain a valid total_chunks value.")

    normalized = {
        "version": 1,
        "fingerprint": dict(fingerprint),
        "total_chunks": total_chunks,
        "completed_chunks": records,
        "updated_at": _now(),
    }
    checkpoint_file.parent.mkdir(parents=True, exist_ok=True)
    _write_manifest(checkpoint_file, normalized)

    metadata = {
        "available": True,
        "file": "checkpoints/resume.json",
        "version": 1,
        "completed_chunk_count": len(records),
        "total_chunks": total_chunks,
        "fingerprint": dict(fingerprint),
        "updated_at": normalized["updated_at"],
    }
    return update_project(project_dir, checkpoint=metadata)


def load_resume_checkpoint(project_path: str | Path) -> dict[str, Any] | None:
    """Load chunk records referenced by the project's compact manifest metadata."""
    project = open_project(project_path)
    metadata = project.get("checkpoint")
    if not isinstance(metadata, Mapping) or not metadata.get("available"):
        return None

    relative = metadata.get("file")
    if relative != "checkpoints/resume.json":
        raise ValueError("Project resume checkpoint path is invalid.")
    checkpoint_file = Path(project["project_path"]) / relative
    try:
        payload = json.loads(checkpoint_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Could not read resume checkpoint: {exc}") from exc
    if not isinstance(payload, dict) or payload.get("version") != 1:
        raise ValueError("Resume checkpoint is corrupt or uses an unsupported version.")
    if payload.get("fingerprint") != metadata.get("fingerprint"):
        raise ValueError("Resume checkpoint fingerprint does not match project metadata.")
    records = payload.get("completed_chunks")
    if not isinstance(records, list):
        raise ValueError("Resume checkpoint does not contain valid chunk records.")
    return payload
