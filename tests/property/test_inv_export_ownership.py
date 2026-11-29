# SPDX-License-Identifier: MIT
"""Invariant 5: an export folder is replaced only when every entry under it is a file
its export.json lists with the recorded sha256 (deleted listed files are fine); any
foreign, edited or symlinked entry refuses, and the check itself changes nothing."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from ontology.engine import jobs
from ontology.engine.export_job import EXPORT_MARKER, check_replaceable

_FILES = st.sets(
    st.sampled_from(["ontology.ttl", "report.md", "okf/index.md", "okf/concepts/a.md",
                     "ossie/model.json", "upstream/x.json", "upstream/deep/y.json"]),
    min_size=1,
)  # fmt: skip
_CHANGES = st.lists(
    st.sampled_from(["extra_file", "extra_dir", "edit", "delete", "symlink_file",
                     "symlink_dir", "drop_hashes", "drop_list", "bad_list"]),
    max_size=3,
    unique=True,
)  # fmt: skip


def _snapshot(root: Path) -> dict[str, bytes | str]:
    out: dict[str, bytes | str] = {}
    for dirpath, dirnames, filenames in os.walk(root):
        for name in dirnames + filenames:
            p = Path(dirpath) / name
            rel = p.relative_to(root).as_posix()
            if p.is_symlink():
                out[rel] = "-> " + os.readlink(p)
            elif p.is_file():
                out[rel] = p.read_bytes()
            else:
                out[rel] = "dir"
    return out


@given(_FILES, _CHANGES, st.data())
def test_check_replaceable_accepts_only_the_exporters_own_files(files, changes, data):
    with tempfile.TemporaryDirectory() as tmp:
        final = Path(tmp) / "r0001"
        outside = Path(tmp) / "outside.txt"
        outside.write_text("not the exporter's", encoding="utf-8")
        hashes = {}
        for rel in sorted(files):
            p = final / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(f"content of {rel}", encoding="utf-8")
            hashes[rel] = hashlib.sha256(p.read_bytes()).hexdigest()
        marker = {"files": sorted(files), "file_sha256": hashes}
        foreign = False
        edited: set[str] = set()
        for change in changes:
            target = data.draw(st.sampled_from(sorted(files)))
            if change == "extra_file":
                (final / "notes.txt").write_text("mine", encoding="utf-8")
                foreign = True
            elif change == "extra_dir":
                (final / "okf" / "drafts").mkdir(parents=True, exist_ok=True)
                foreign = True
            elif change == "edit" and (final / target).is_file():
                (final / target).write_text("edited by the user", encoding="utf-8")
                edited.add(target)
            elif change == "delete" and (final / target).is_file():
                (final / target).unlink()
                edited.discard(target)  # a deleted listed file is fine, edited or not
            elif change == "symlink_file":
                (final / "link.md").symlink_to(outside)
                foreign = True
            elif change == "symlink_dir":
                (final / "linkdir").symlink_to(Path(tmp), target_is_directory=True)
                foreign = True
            elif change == "drop_hashes":
                marker.pop("file_sha256", None)
                foreign = True
            elif change == "drop_list":
                marker.pop("files", None)
                foreign = True
            elif change == "bad_list":
                marker["files"] = [*marker.get("files", []), "../escape.txt"]
                foreign = True
        foreign = foreign or bool(edited)
        (final / EXPORT_MARKER).write_text(json.dumps(marker), encoding="utf-8")
        before = _snapshot(Path(tmp))
        if foreign:
            with pytest.raises(jobs.JobError):
                check_replaceable(None, final)  # type: ignore[arg-type]
        else:
            listed = check_replaceable(None, final)  # type: ignore[arg-type]
            assert listed == set(files) | {EXPORT_MARKER}
        assert _snapshot(Path(tmp)) == before  # the check never changes anything


def test_missing_or_empty_folder_needs_no_check(tmp_path):
    assert check_replaceable(None, tmp_path / "absent") is None  # type: ignore[arg-type]
    (tmp_path / "empty").mkdir()
    assert check_replaceable(None, tmp_path / "empty") is None  # type: ignore[arg-type]
    (tmp_path / "nomarker").mkdir()
    (tmp_path / "nomarker" / "a.txt").write_text("x", encoding="utf-8")
    with pytest.raises(jobs.JobError):
        check_replaceable(None, tmp_path / "nomarker")  # type: ignore[arg-type]
