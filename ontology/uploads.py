# SPDX-License-Identifier: MIT
"""Location-independent upload locators.

A source created from an upload records ``{"path": <absolute>, "recursive": ..., "upload":
<path relative to the uploads directory>}``. Readers do not trust the absolute path: when the
source is an upload (it carries ``upload``, or its path lies under a known uploads root) the
file is looked up under the *current* uploads directory, so moving ``uploads/`` to another
mount (single node -> shared directory, or another mount point on each node) needs no
rewrite of the store. Sources that are not uploads, and paths already under the current
uploads directory, resolve to exactly what was stored.
"""

from __future__ import annotations

import json
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ontology.config import Settings


def _settings(settings: Settings | None) -> Settings:
    if settings is not None:
        return settings
    from ontology.config import Settings as _S

    return _S.from_env()


def _data(locator: str | dict[str, Any]) -> dict[str, Any]:
    if isinstance(locator, dict):
        return locator
    data = json.loads(locator)
    if not isinstance(data, dict):
        raise ValueError("a file locator is a JSON object")
    return data


def _relative_to(path: Path, root: Path) -> Path | None:
    """*path* relative to *root* (compared as written, then fully resolved), else None."""
    for a, b in ((path, root), (_safe_resolve(path), _safe_resolve(root))):
        try:
            return a.relative_to(b)
        except ValueError:
            continue
    return None


def _safe_resolve(path: Path) -> Path:
    try:
        return path.resolve()
    except OSError:
        return path


def _safe_rel(rel: str) -> str | None:
    pure = PurePosixPath(rel)
    if not rel or pure.is_absolute() or ".." in pure.parts:
        return None
    return pure.as_posix()


def upload_marker(settings: Settings | None, path: Path | str) -> str | None:
    """The ``upload`` value for a source whose files are at *path*: the path relative to the
    uploads directory (posix), or None when *path* is not under it."""
    path = Path(path)
    if "uploads" not in path.parts and "uploads" not in _safe_resolve(path).parts:
        return None  # cheap exit: never load the settings for a plain path
    rel = _relative_to(path, Path(_settings(settings).uploads_dir))
    if rel is None or not rel.parts:
        return None
    return rel.as_posix()


def upload_relative(settings: Settings | None, locator: str | dict[str, Any]) -> str | None:
    """The upload-relative path of *locator* (None when it is not upload-backed)."""
    data = _data(locator)
    marker = _safe_rel(str(data.get("upload") or ""))
    if marker:
        return marker
    path = Path(str(data["path"]))
    if "uploads" not in path.parts and "uploads" not in _safe_resolve(path).parts:
        return None
    s = _settings(settings)
    for root in (Path(s.uploads_dir), Path(s.home) / "uploads"):
        rel = _relative_to(path, root)
        if rel is not None and rel.parts:
            return rel.as_posix()
    return None


def resolve_upload_path(settings: Settings | None, locator: str | dict[str, Any]) -> Path:
    """Where the files of a ``files``/``documents`` locator are *now* (see the module
    docstring). Not resolved further: callers ``.resolve()`` as they always did."""
    data = _data(locator)
    path = Path(str(data["path"]))
    if "upload" not in data and "uploads" not in path.parts:
        if "uploads" not in _safe_resolve(path).parts:
            return path
    s = _settings(settings)
    uploads = Path(s.uploads_dir)
    if _relative_to(path, uploads) is not None:
        return path  # already where uploads live: exactly what was stored
    rel = upload_relative(s, data)
    return uploads / rel if rel else path


def missing_uploads(store: Any, settings: Settings) -> list[tuple[str, str, Path]]:
    """``(project slug, source name, resolved path)`` of every upload-backed source whose
    files are not where the current uploads directory says (``onto doctor``, shared mode)."""
    slugs = {p.id: p.slug for p in store.list_projects(include_archived=True)}
    out: list[tuple[str, str, Path]] = []
    for source in store.list_all_sources():
        if source.kind not in ("files", "documents"):
            continue
        try:
            data = _data(source.locator)
            if upload_relative(settings, data) is None:
                continue
            path = resolve_upload_path(settings, data)
        except (ValueError, KeyError, TypeError):
            continue
        if not path.exists():
            out.append((slugs.get(source.project_id, source.project_id), source.name, path))
    return out
