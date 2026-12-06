# SPDX-License-Identifier: MIT
"""Acceptance: in the hanbit sample one can follow a column to the table it came from and to
the concepts that use it. The structured files go through the real planner, sampler and
profiler over DuckDB (as the build's load step does), a snapshot has the real shapes (a Term
per table, a foreign-key property for a key column, a document concept merged into a Term),
and one ``GET .../sources/hanbit/profile`` answer carries the whole path."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import duckdb
import pytest

from ontology.engine import jobs
from ontology.ontology import model as m
from ontology.structured import loaders, pipeline
from ontology.structured.loaders import LoadReport, TableReport
from tests.test_jobs import (
    FakeClient,
    _service_reachable,  # noqa: F401 - autouse fixture
)
from tests.test_permissions import Env
from tests.test_source_profile_api import _confirm, _get, _save

HANBIT = Path(__file__).resolve().parent.parent / "samples" / "hanbit" / "structured"
TERM_DEPT = "term-0a1b2c3d-1111-4222-8333-444455556666"
TERM_EMP = "term-9f8e7d6c-1111-4222-8333-444455556666"
TERM_CON = "term-5e7e3465-a1c7-4e0e-8b70-36e67c380d8e"


@pytest.fixture
def env(isolated_env, monkeypatch):
    e = Env(monkeypatch, ONTOLOGY_DATA_GRADES="1")
    # these tests read profiles of Restricted (unconfirmed) data as the admin: clear them for it
    e.accounts.set_clearance(e.users["admin@example.com"].id, "R")
    return e


def _real_loader(monkeypatch, client):
    """The real loader's plan -> sample -> profile sequence over DuckDB (no Postgres)."""

    def fake_load(
        files, pg_database, settings, *, on_sample=None, on_profile=None, sample_rows=1000, **kw
    ):
        duck = duckdb.connect()
        plans = loaders.read_tables(list(files), duck, [])
        report = LoadReport(pg_database=pg_database, manifest=loaders.table_manifest(plans))
        report.tables = [
            TableReport(
                p.name,
                p.source_file,
                p.sheet,
                1,
                [{"name": c.name, "original": c.original, "type": c.pg_type} for c in p.columns],
            )
            for p in plans
        ]
        if on_sample is not None:
            loaders.sample_tables(plans, duck, sample_rows, on_sample)
        if on_profile is not None:
            on_profile(plans, duck)
        duck.close()
        return report

    monkeypatch.setattr("ontology.structured.loaders.load_files_to_postgres", fake_load)

    def fake_ingest(db, settings):
        client.databases[db] = "db-1"
        return {"tables": 1}

    monkeypatch.setattr(jobs, "upstream_ingest", fake_ingest)
    monkeypatch.setattr(jobs, "upstream_compile", lambda db, settings: {"tables_compiled": 1})
    monkeypatch.setattr(
        jobs, "ensure_vector_tables", lambda settings: {"embedding_dim": 1024, "vector_tables": {}}
    )
    monkeypatch.setattr(jobs, "catalog_snapshot", lambda db, settings: {})


def _model():
    cls, prop = m.OClass, m.OProperty
    model = m.MergedOntology(name="x", base="http://x/")
    model.classes = {
        TERM_DEPT: cls(TERM_DEPT, "Department", "structured", term_id="d"),
        TERM_EMP: cls(TERM_EMP, "Employee", "structured", term_id="e"),
        TERM_CON: cls(TERM_CON, "Contract", "structured", term_id="c"),
        "concept-직원": cls("concept-직원", "직원", "document", kind="entity"),
    }
    dept_id, amount_id = (
        "a1111111-2222-4333-8444-555555555555",
        "b1111111-2222-4333-8444-555555555555",
    )
    model.properties = {
        f"attr-{dept_id}": prop(
            f"attr-{dept_id}", "datatype", "부서코드", TERM_DEPT, "xsd:string", "structured",
            source_column="public.departments.부서코드", owner="hanbit",
        ),
        f"attr-{amount_id}": prop(
            f"attr-{amount_id}", "datatype", "계약금액", TERM_CON, "xsd:integer", "structured",
            source_column="public.contracts.계약금액", owner="hanbit",
        ),
        # the key column is not an attribute: only the fk- property carries it
        f"fk-{dept_id}-0": prop(
            f"fk-{dept_id}-0", "object", "부서코드 refers to Department", TERM_EMP, TERM_DEPT,
            "semantic_fk", source_column="public.employees.부서코드", owner="hanbit",
        ),
    }  # fmt: skip
    model.merges = [m.OMerge("concept-직원", "직원", "entity", TERM_EMP, 0.9)]
    return model


def _cells() -> set[str]:
    """Every text cell of the sample's employee names (the personal-data column)."""
    with sqlite3.connect(f"file:{HANBIT / 'employees.sqlite'}?mode=ro", uri=True) as db:
        return {r[0] for r in db.execute("SELECT 성명 FROM employees")}


def _col(body, table, name):
    t = next(t for t in body["tables"] if t["name"] == table)
    return next(c for c in t["columns"] if c["name"] == name)


def test_follow_a_column_to_its_table_and_its_concepts(env, monkeypatch, caplog):
    client = FakeClient()
    _real_loader(monkeypatch, client)
    pipeline.add_source(env.beta, str(HANBIT), name="hanbit")
    caplog.set_level("DEBUG")
    result = jobs.run_structured(
        "hanbit", settings=env.settings, store=env.beta, client=client, resume=False
    )
    assert result.status == "succeeded"
    _save(env, _model())

    body = _get(env.admin).json()
    assert body["kind"] == "files" and body["grade"]["confirmed"] is None
    emp = next(t for t in body["tables"] if t["name"] == "employees")
    assert emp["origin"] == {"kind": "sqlite", "file": "employees.sqlite"}
    assert emp["rows"] == 80
    dept = _col(body, "employees", "부서코드")
    assert dept["references"] == {"table": "departments", "column": "부서코드"}
    assert [(c["label"], c["kind"]) for c in dept["concepts"]] == [
        ("Employee", "term"),
        ("직원", "entity"),
    ]  # the Term that owns the key and the document concept merged into it
    assert _col(body, "departments", "부서코드")["concepts"][0]["label"] == "Department"
    parent = _col(body, "departments", "상위부서코드")  # REFERENCES its own table: no fk- property
    assert parent["references"] == {"table": "departments", "column": "부서코드"}
    assert parent["concepts"][0]["label"] == "Department"
    assert _col(body, "contracts", "계약금액")["concepts"][0]["label"] == "Contract"

    # unconfirmed: counts and types, no value anywhere
    amount = _col(body, "contracts", "계약금액")
    assert amount["masked"] == "unconfirmed" and amount["distinct"] > 0
    assert not {"min", "max", "top"} & set(amount)
    for cell in _cells():
        assert cell not in json.dumps(body, ensure_ascii=False)

    # confirmed Internal: numbers show their range, personal data stays masked
    _confirm(env, "hanbit", "S")
    after = _get(env.admin).json()
    amount = _col(after, "contracts", "계약금액")
    assert "masked" not in amount and amount["min"] <= amount["max"]
    name = _col(after, "employees", "성명")
    assert name["masked"] == "rule" and name["rule"] == "name" and "top" not in name
    for cell in _cells():
        assert cell not in json.dumps(after, ensure_ascii=False)

    # no cell value in the run's step details or in any log
    logs = (env.settings.logs_dir / "jobs.log").read_text() + caplog.text
    steps = json.dumps(
        [s.detail for s in env.beta.get_steps(result.run_id)], ensure_ascii=False, default=str
    ) + repr(result.details)
    for cell in _cells():
        assert cell not in logs and cell not in steps
