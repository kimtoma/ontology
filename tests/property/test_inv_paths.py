# SPDX-License-Identifier: MIT
"""Invariant 7: no request path reaches a file outside the UI bundle or the project's
export folder (``..``, ``%2e``, NUL, backslashes, absolute paths, symlinks)."""

from __future__ import annotations

import os
import unicodedata
from pathlib import Path
from urllib.parse import quote

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from hypothesis import example, given
from hypothesis import strategies as st

from ontology.config import Settings
from ontology.engine.export_job import project_exports_dir
from ontology.store.db import Store
from ontology.web import api as web_api
from ontology.web import app as web

SECRET = "TOP-SECRET-OUTSIDE"
_SEGMENT = st.one_of(
    st.sampled_from(["..", ".", "%2e%2e", "%2E.", "..%2f", "%2f", "%5c", "..\\..", "%00",
                     "secret.txt", "okf", "a.md", "r0001", "", "~", "%252e%252e", "/etc",
                     "C:", "link.md", "linkdir", "ｓecret.txt", "..;", "%c0%ae%c0%ae"]),
    st.text(st.characters(blacklist_categories=("Cs",)), max_size=6).map(
        lambda s: quote(s, safe="")
    ),
)  # fmt: skip
url_path = st.lists(_SEGMENT, min_size=1, max_size=5).map("/".join)


@given(st.text(max_size=40))
@example("../x")
@example("okf/../../x")
@example("a/b/c/d")
@example("ｏkf/a.md")
def test_export_path_ok_implies_a_path_under_the_root(path):
    if not web_api._export_path_ok(path):
        return
    root = Path("/exports/p/r0001")
    resolved = Path(os.path.normpath(root / unicodedata.normalize("NFC", path)))
    assert resolved.is_relative_to(root) and resolved != root
    parts = unicodedata.normalize("NFC", path).split("/")
    assert 1 <= len(parts) <= web_api.EXPORT_PATH_DEPTH
    assert not any(p in ("", ".", "..") or p.startswith((".", "_")) for p in parts)


@pytest.fixture
def ui(tmp_path):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<!doctype html><title>Ontology</title>", encoding="utf-8")
    (dist / "assets" / "a.js").write_text("console.log(1)", encoding="utf-8")
    (tmp_path / "secret.txt").write_text(SECRET, encoding="utf-8")
    (dist / "link.md").symlink_to(tmp_path / "secret.txt")
    app = FastAPI()
    web_api.install_ui(app, dist)
    return TestClient(app)


@given(url_path)
@example("../secret.txt")
@example("%2e%2e/secret.txt")
@example("..%2fsecret.txt")
@example("link.md")
@example("assets/x%00.js")
def test_ui_paths_never_serve_a_file_outside_the_bundle(ui, path):
    resp = ui.get(f"/ui/{path}")
    assert SECRET not in resp.text, path
    assert resp.status_code in (200, 400, 404), (path, resp.status_code)
    if resp.status_code == 200:  # a bundle file or the SPA index
        assert resp.text in ("<!doctype html><title>Ontology</title>", "console.log(1)"), path


@pytest.fixture
def exports(isolated_env):
    settings = Settings.from_env()
    store = Store.for_home(settings.home)
    root = project_exports_dir(settings, store.project())
    rev = root / "r0001"
    (rev / "okf").mkdir(parents=True)
    (rev / "okf" / "a.md").write_text("# a", encoding="utf-8")
    (rev / "report.md").write_text("report", encoding="utf-8")
    for p in (root / "secret.txt", root.parent / "secret.txt", isolated_env / "secret.txt"):
        p.write_text(SECRET, encoding="utf-8")
    (rev / "link.md").symlink_to(root / "secret.txt")
    (rev / "linkdir").symlink_to(root, target_is_directory=True)
    client = TestClient(web.create_app(settings))
    assert client.get("/api/exports/r0001/okf/a.md").status_code == 200  # the setup works
    return client


@given(st.sampled_from(["r0001", "1", "0001", "r1", "..", "%2e%2e", "r0001%2f..", "9" * 5000,
                        "%C2%B2", "%D9%A1", "r%D9%A0%D9%A0%D9%A0%D9%A1"]),
       url_path)  # fmt: skip
@example("r0001", "../secret.txt")
@example("r0001", "linkdir/secret.txt")
@example("r0001", "link.md")
@example("..", "secret.txt")
@example("r0001", "okf/%2e%2e/%2e%2e/secret.txt")
@example("9" * 5000, "report.md")  # found: int() refused it -> 500
@example("%C2%B2", "report.md")  # found: "²".isdigit() but int("²") fails -> 500
def test_export_downloads_never_leave_the_revision_folder(exports, rev, path):
    resp = exports.get(f"/api/exports/{rev}/{path}")
    assert SECRET not in resp.text, (rev, path)
    assert resp.status_code in (200, 400, 404), (rev, path, resp.status_code)
    # literal dot segments are resolved by the client (httpx, browsers) before sending:
    # "r0001/.." asks for /api/exports, another route; %2e%2e reaches the server as is
    if resp.status_code == 200 and resp.request.url.path.startswith("/api/exports/"):
        assert resp.text in ("# a", "report"), (rev, path)
