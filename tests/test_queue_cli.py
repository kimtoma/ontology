# SPDX-License-Identifier: MIT
"""``onto up --role``, the worker process spec and ``ONTOLOGY_RUN_MODE`` (no Postgres needed)."""

from __future__ import annotations

import dataclasses

import pytest

from ontology.config import Settings
from ontology.engine.supervisor import ROLES, Supervisor, build_specs, format_status


def _settings(tmp_path, monkeypatch, **kw) -> Settings:
    monkeypatch.setenv("ONTOLOGY_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("ONTOLOGY_STORE", raising=False)
    monkeypatch.delenv("ONTOLOGY_RUN_MODE", raising=False)
    return dataclasses.replace(Settings.from_env(), **kw)


def names(specs) -> list[str]:
    return [s.name for s in specs]


def test_the_default_start_is_unchanged(tmp_path, monkeypatch):
    s = _settings(tmp_path, monkeypatch)
    assert s.run_mode == "inline"
    for role in ("all", "api", None):
        assert names(build_specs(s, role)) == ["service", "backend"]


def test_roles_in_queue_mode(tmp_path, monkeypatch):
    s = _settings(tmp_path, monkeypatch, store_backend="postgres", run_mode="queue")
    assert names(build_specs(s, "all")) == ["service", "backend", "worker"]
    assert names(build_specs(s, "api")) == ["service", "backend"]
    assert names(build_specs(s, "worker")) == ["service", "backend", "worker"]
    assert names(build_specs(s, None)) == ["service", "backend", "worker"]  # down/status
    worker = build_specs(s, "worker")[-1]
    assert worker.argv[-2:] == ["ontology", "worker"] or worker.argv[-1] == "worker"
    assert worker.port == 0 and worker.health_urls == ()
    assert ROLES == ("all", "api", "worker")


def test_down_and_status_know_a_worker_that_is_still_running(tmp_path, monkeypatch):
    s = _settings(tmp_path, monkeypatch)
    s.run_dir.mkdir(parents=True, exist_ok=True)
    (s.run_dir / "worker.pid").write_text("1\n")
    assert names(build_specs(s, None)) == ["service", "backend", "worker"]
    sup = Supervisor.from_settings(s)
    assert "-" in format_status(sup.status()).splitlines()[-1].split()  # no port column value


def test_queue_mode_needs_postgres(tmp_path, monkeypatch):
    monkeypatch.setenv("ONTOLOGY_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("ONTOLOGY_STORE", "sqlite")
    monkeypatch.setenv("ONTOLOGY_RUN_MODE", "queue")
    with pytest.raises(ValueError, match="ONTOLOGY_RUN_MODE.*ONTOLOGY_STORE=postgres"):
        Settings.from_env()
    monkeypatch.setenv("ONTOLOGY_RUN_MODE", "sideways")
    with pytest.raises(ValueError, match="ONTOLOGY_RUN_MODE must be one of inline, queue"):
        Settings.from_env()
    monkeypatch.setenv("ONTOLOGY_STORE", "postgres")
    monkeypatch.setenv("ONTOLOGY_RUN_MODE", "queue")
    assert Settings.from_env().run_mode == "queue"
