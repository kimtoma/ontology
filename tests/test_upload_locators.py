# SPDX-License-Identifier: MIT
"""Upload locators survive moving ``uploads/`` (single node -> shared directory, or another
mount point): readers resolve them under the current uploads directory."""

from __future__ import annotations

import dataclasses
import json
import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ontology.config import Settings
from ontology.engine.extract import documents_target
from ontology.store.db import Store
from ontology.structured import pipeline
from ontology.uploads import missing_uploads, resolve_upload_path, upload_marker
from ontology.web import app as web
from ontology.web.runs import RunManager

API = "/api"


def _app(settings):
    return TestClient(web.create_app(settings, runs=RunManager(settings, jobs={})))


@pytest.fixture
def two_homes(isolated_env, tmp_path):
    """A SQLite home with an uploaded files source and a documents source, and the same
    installation seen with ONTOLOGY_SHARED_DIR pointing elsewhere."""
    old = Settings.from_env()
    c = _app(old)
    resp = c.post(
        f"{API}/sources",
        data={"name": "shop", "kind": "files"},
        files=[("files", ("a.csv", b"x\n1\n", "text/csv"))],
    )
    assert resp.status_code == 201, resp.text
    resp = c.post(
        f"{API}/sources",
        data={"name": "notes", "kind": "documents"},
        files=[("files", ("n.md", b"# hi\n", "text/markdown"))],
    )
    assert resp.status_code == 201, resp.text
    shared = tmp_path / "elsewhere" / "shared"
    new = dataclasses.replace(old, store_backend="postgres", shared_dir=shared)
    store = Store.for_home(old.home)
    return {"old": old, "new": new, "shared": shared, "store": store, "c": c}


def test_new_uploads_record_a_relative_marker(two_homes):
    store, old = two_homes["store"], two_homes["old"]
    for name, rel in (("shop", "shop"), ("notes", "notes")):
        data = json.loads(store.get_source(name).locator)
        assert data["upload"] == rel
        assert (
            Path(data["path"]) == Path(old.uploads_dir).resolve() / rel
            or Path(data["path"]) == Path(old.uploads_dir) / rel
        )


def test_default_mode_resolves_to_exactly_what_was_stored(two_homes):
    store, old = two_homes["store"], two_homes["old"]
    for name in ("shop", "notes"):
        stored = json.loads(store.get_source(name).locator)["path"]
        assert str(resolve_upload_path(old, store.get_source(name).locator)) == stored


def test_a_plain_path_is_never_touched(tmp_path, isolated_env):
    settings = Settings.from_env()
    locator = json.dumps({"path": str(tmp_path / "data"), "recursive": False})
    assert resolve_upload_path(settings, locator) == tmp_path / "data"
    assert upload_marker(settings, tmp_path / "data") is None


def test_moved_uploads_resolve_and_build_readers_find_them(two_homes):
    store, new, shared = two_homes["store"], two_homes["new"], two_homes["shared"]
    shared.mkdir(parents=True)
    shutil.move(str(Path(two_homes["old"].home) / "uploads"), str(shared / "uploads"))
    shop, notes = store.get_source("shop"), store.get_source("notes")
    files = pipeline.files_locator(shop, new).files()
    assert [f.name for f in files] == ["a.csv"] and files[0].is_file()
    target, _ = documents_target(notes, new)
    assert target == shared / "uploads" / "notes" and (target / "n.md").is_file()
    assert missing_uploads(store, new) == []


def test_unmoved_files_are_reported_by_name(two_homes):
    store, new = two_homes["store"], two_homes["new"]
    missing = missing_uploads(store, new)
    assert {(slug, name) for slug, name, _ in missing} == {
        ("default", "shop"),
        ("default", "notes"),
    }


def test_doctor_fails_naming_the_source_until_the_files_are_moved(two_homes, monkeypatch):
    from ontology.doctor import check_shared_dir

    new, shared = two_homes["new"], two_homes["shared"]
    shared.mkdir(parents=True)
    monkeypatch.setattr(Store, "for_settings", classmethod(lambda cls, s: two_homes["store"]))
    check = check_shared_dir(new)
    assert check.status == "FAIL" and "default/shop" in check.detail
    shutil.move(str(Path(two_homes["old"].home) / "uploads"), str(shared / "uploads"))
    assert check_shared_dir(new).status == "OK"


def test_deleting_a_moved_source_removes_its_upload_directory(two_homes):
    new, shared = two_homes["new"], two_homes["shared"]
    shared.mkdir(parents=True)
    shutil.move(str(Path(two_homes["old"].home) / "uploads"), str(shared / "uploads"))
    # same store, SQLite backend (never touch a Postgres server from this test)
    c = _app(dataclasses.replace(new, store_backend="sqlite"))
    gone = c.delete(f"{API}/sources/shop", params={"force": True})
    assert gone.status_code == 200, gone.text
    assert not (shared / "uploads" / "shop").exists()
    assert (shared / "uploads" / "notes" / "n.md").is_file()


def test_an_old_absolute_only_locator_under_the_node_local_uploads_still_resolves(two_homes):
    """A row written before the marker existed (absolute path under ``<home>/uploads``)."""
    store, old, new, shared = (
        two_homes["store"],
        two_homes["old"],
        two_homes["new"],
        two_homes["shared"],
    )
    legacy = json.dumps({"path": str(Path(old.home) / "uploads" / "shop"), "recursive": False})
    shared.mkdir(parents=True)
    shutil.move(str(Path(old.home) / "uploads"), str(shared / "uploads"))
    assert resolve_upload_path(new, legacy) == shared / "uploads" / "shop"
    _ = store


def test_store_migrate_shared_dir_prints_the_move_commands(two_homes, tmp_path, monkeypatch):
    """No Postgres needed: the plan is built from the SQLite home."""
    from ontology.cli_ops import _shared_dir_plan
    from ontology.store.db import home_db_path

    old, shared = two_homes["old"], two_homes["shared"]
    commands, pending = _shared_dir_plan(old, home_db_path(old.home), shared)
    assert any("uploads" in c and "cp -a" in c for c in commands)
    assert sorted(pending) == ["default/notes", "default/shop"]
