# SPDX-License-Identifier: MIT
"""Helpers for the tests of shared mode: several "nodes" (Store handles or whole apps with
their own home and owner id) on ONE Postgres schema and one shared directory."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from conftest import PG_HOST, PG_PORT, make_pg_backend

from ontology.config import Settings


def node_owner(name: str) -> str:
    """An owner id ``<host>:<pid>:<start uuid>`` of the fake node *name*."""
    return f"{name}:{abs(hash(name)) % 90000 + 1000}:{uuid.uuid4().hex}"


@dataclass
class Node:
    name: str
    settings: Settings
    owner: str
    app: Any = None
    client: Any = None


def shared_env(monkeypatch, tmp_path: Path, schema: str, name: str, *, auth: str = "off") -> None:
    """Environment of node *name*: its own home (run/, logs/, cache/), the same schema, the
    same shared directory."""
    monkeypatch.setenv("ONTOLOGY_HOME", str(tmp_path / name / "home"))
    monkeypatch.setenv("ONTOLOGY_EXPORTS_DIR", str(tmp_path / "shared" / "exports"))
    monkeypatch.setenv("ONTOLOGY_SHARED_DIR", str(tmp_path / "shared"))
    monkeypatch.setenv("ONTOLOGY_AUTH", auth)
    monkeypatch.setenv("ONTOLOGY_STORE", "postgres")
    monkeypatch.setenv("ONTOLOGY_STORE_SCHEMA", schema)
    monkeypatch.setenv("POSTGRES_HOST", PG_HOST)
    monkeypatch.setenv("POSTGRES_PORT", str(PG_PORT))
    monkeypatch.setenv("POSTGRES_USER", "ontology")
    monkeypatch.setenv("POSTGRES_PASSWORD", "")
    monkeypatch.setenv("POSTGRES_DATABASE", "ontology")


def new_schema() -> str:
    return f"onto_store_test_{uuid.uuid4().hex[:10]}"


def drop(schema: str) -> None:
    from ontology.store.backend import close_pools

    make_pg_backend(schema).drop_schema()
    close_pools()


def make_node(monkeypatch, tmp_path, schema: str, name: str, *, jobs=None, auth="off") -> Node:
    """A whole app (``create_app``) for node *name*: its Store and RunManager carry the
    node's owner id."""
    from fastapi.testclient import TestClient

    from ontology.store import db as store_db
    from ontology.web import app as web
    from ontology.web.runs import RunManager

    shared_env(monkeypatch, tmp_path, schema, name, auth=auth)
    settings = Settings.from_env()
    owner = node_owner(name)
    monkeypatch.setattr(store_db, "PROCESS_OWNER", owner)  # read when a Store is created
    runs = RunManager(settings, jobs=jobs if jobs is not None else dict)
    app = web.create_app(settings, runs=runs)
    return Node(name, settings, owner, app, TestClient(app))
