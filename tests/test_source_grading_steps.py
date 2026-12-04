# SPDX-License-Identifier: MIT
"""Grade detection wired into the build steps (files, database, documents)."""

import duckdb
import pytest

from ontology import source_grading
from ontology.config import Settings
from ontology.engine import jobs
from ontology.store.db import Store
from ontology.structured import loaders
from ontology.structured.loaders import LoadReport, TableReport
from tests.test_extract_job import _backends, _run
from tests.test_extract_job import env as docs_src  # noqa: F401 - fixture
from tests.test_jobs import (
    _db_source_env,
    _service_reachable,  # noqa: F401 - autouse fixture
    build,
)
from tests.test_jobs import env as jobs_src  # noqa: F401 - fixture

SECRET_EMAIL = "kim.secret@example.com"


@pytest.fixture
def env(jobs_src):  # noqa: F811
    return jobs_src


@pytest.fixture
def docs_env(docs_src):  # noqa: F811
    return docs_src


def _grades_on(monkeypatch):
    monkeypatch.setenv("ONTOLOGY_DATA_GRADES", "1")


def _real_sampling_loader(monkeypatch, calls=None):
    """A loader that plans and samples with the real code over DuckDB (no Postgres)."""

    def fake_load(files, pg_database, settings, *, on_sample=None, sample_rows=1000, **kw):
        if calls is not None:
            calls.append(on_sample)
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
        duck.close()
        return report

    monkeypatch.setattr("ontology.structured.loaders.load_files_to_postgres", fake_load)


# --- files ------------------------------------------------------------------------------


def test_files_flag_on_detects_phone_and_email_columns(env, monkeypatch, tmp_path):
    _grades_on(monkeypatch)
    settings, store, client, calls = env
    settings = Settings.from_env()
    assert settings.data_grades
    data = tmp_path / "files"
    (data / "a.csv").write_text(f"phone,contact,n\n010,{SECRET_EMAIL},1\n011,b@example.com,2\n")
    _real_sampling_loader(monkeypatch)
    result = jobs.run_structured(
        "demo", settings=settings, store=store, client=client, resume=False
    )
    row = store.get_source_grade(store.get_source("demo").id)
    assert row["detected"] == "C" and row["confirmed"] is None
    cols = {(c["column"], c["rule"]) for c in row["findings"]["columns"]}
    assert cols == {("phone", "phone"), ("contact", "email")}
    assert SECRET_EMAIL not in repr(row) + repr(result.details)


def test_files_flag_off_is_unchanged(env, monkeypatch):
    settings, store, client, calls = env
    seen = []
    _real_sampling_loader(monkeypatch, seen)
    result = build(env)
    assert seen == [None]  # the loader got no on_sample
    assert store.get_source_grade(store.get_source("demo").id) is None
    assert set(result.details["load"]) - {"seconds"} == {
        "report",
        "tables",
        "rows",
        "schema_changes",
        "dropped_tables",
        "invalidated",
    }


def test_files_detail_has_no_grade_content(env, monkeypatch, tmp_path):
    _grades_on(monkeypatch)
    settings, store, client, calls = env
    (tmp_path / "files" / "a.csv").write_text(f"contact\n{SECRET_EMAIL}\n")
    _real_sampling_loader(monkeypatch)
    result = jobs.run_structured(
        "demo", settings=Settings.from_env(), store=store, client=client, resume=False
    )
    assert set(result.details["load"]) - {"seconds"} == {
        "report",
        "tables",
        "rows",
        "schema_changes",
        "dropped_tables",
        "invalidated",
    }
    assert SECRET_EMAIL not in repr(result.details)


def test_files_detection_failure_never_fails_the_build(env, monkeypatch, tmp_path):
    _grades_on(monkeypatch)
    settings, store, client, calls = env
    (tmp_path / "files" / "a.csv").write_text("phone\n1\n")
    _real_sampling_loader(monkeypatch)

    def boom(*a, **k):
        raise RuntimeError("detector exploded")

    monkeypatch.setattr(source_grading, "grade_columns", boom)
    result = jobs.run_structured(
        "demo", settings=Settings.from_env(), store=store, client=client, resume=False
    )
    assert result.status == "succeeded"
    row = store.get_source_grade(store.get_source("demo").id)
    assert row["detected"] is None and row["findings"] == {"incomplete": "failed"}


def test_files_unsampled_tables_are_not_checked(env, monkeypatch):
    """A loader that sampled nothing must not leave an "O" grade behind."""
    _grades_on(monkeypatch)
    settings, store, client, calls = env  # the default fake_load never calls on_sample
    result = jobs.run_structured(
        "demo", settings=Settings.from_env(), store=store, client=client, resume=False
    )
    assert result.status == "succeeded"
    row = store.get_source_grade(store.get_source("demo").id)
    assert row["detected"] is None and row["findings"] == {"incomplete": "failed"}


def test_files_zero_tables_is_empty_not_public(env, monkeypatch):
    _grades_on(monkeypatch)
    settings, store, client, calls = env

    def fake_load(files, pg_database, settings, *, on_sample=None, **kw):
        return LoadReport(pg_database=pg_database, manifest={})

    monkeypatch.setattr("ontology.structured.loaders.load_files_to_postgres", fake_load)
    result = jobs.run_structured(
        "demo", settings=Settings.from_env(), store=store, client=client, resume=False
    )
    assert result.status == "succeeded"
    row = store.get_source_grade(store.get_source("demo").id)
    assert row["detected"] is None and row["findings"] == {"incomplete": "empty"}


def test_files_confirmed_grade_survives_a_rebuild(env, monkeypatch, tmp_path):
    _grades_on(monkeypatch)
    settings, store, client, calls = env
    data = tmp_path / "files" / "a.csv"
    data.write_text("phone\n1\n")
    _real_sampling_loader(monkeypatch)

    def run():
        return jobs.run_structured(
            "demo", settings=Settings.from_env(), store=store, client=client, resume=False
        )

    run()
    sid = store.get_source("demo").id
    store.confirm_source_grades({sid: "S"}, by="tester")
    data.write_text("id\n1\n")
    run()
    row = store.get_source_grade(sid)
    assert row["detected"] == "O"
    assert row["confirmed"] == "S" and row["confirmed_by"] == "tester"


# --- database ---------------------------------------------------------------------------


def _db_catalog(state, columns):
    state["catalog"] = {"public.customers": {"id": "tb1", "columns": columns, "terms": ["t1"]}}


def test_database_flag_on_grades_by_column_names(isolated_env, monkeypatch):
    _grades_on(monkeypatch)
    store, state, resets, run = _db_source_env(isolated_env, monkeypatch)
    _db_catalog(state, {"id": "bigint", "phone": "text", "email": "text"})
    assert run().status == "succeeded"
    row = store.get_source_grade(store.get_source("crm").id)
    assert row["detected"] == "C"
    assert {(c["table"], c["column"]) for c in row["findings"]["columns"]} == {
        ("public.customers", "phone"),
        ("public.customers", "email"),
    }


def _snapshot_count(isolated_env, monkeypatch, *, grades):
    if grades:
        _grades_on(monkeypatch)
    store, state, resets, run = _db_source_env(isolated_env, monkeypatch)
    _db_catalog(state, {"id": "bigint", "phone": "text"})
    queries = []
    real = jobs.catalog_snapshot
    monkeypatch.setattr(jobs, "catalog_snapshot", lambda db, s: queries.append(1) or real(db, s))
    result = run()
    return store, result, len(queries)


def test_database_flag_off_is_unchanged(isolated_env, monkeypatch):
    store, result, off = _snapshot_count(isolated_env, monkeypatch, grades=False)
    assert store.get_source_grade(store.get_source("crm").id) is None
    assert set(result.details["ingest"]) - {"seconds"} == {
        "tables",
        "catalog_database_id",
        "schema_changes",
    }
    assert off == 3  # what a build queried before this feature (grading adds one more)


def test_database_flag_on_adds_one_catalog_read_and_no_detail_key(isolated_env, monkeypatch):
    store, result, on = _snapshot_count(isolated_env, monkeypatch, grades=True)
    assert on == 4
    assert set(result.details["ingest"]) - {"seconds"} == {
        "tables",
        "catalog_database_id",
        "schema_changes",
    }


def test_database_detection_failure_never_fails_the_build(isolated_env, monkeypatch):
    _grades_on(monkeypatch)
    store, state, resets, run = _db_source_env(isolated_env, monkeypatch)
    _db_catalog(state, {"phone": "text"})
    monkeypatch.setattr(
        source_grading, "grade_columns", lambda *a, **k: (_ for _ in ()).throw(ValueError("x"))
    )
    assert run().status == "succeeded"
    row = store.get_source_grade(store.get_source("crm").id)
    assert row["detected"] is None and row["findings"] == {"incomplete": "failed"}


def test_database_empty_catalog_is_not_public(isolated_env, monkeypatch):
    _grades_on(monkeypatch)
    store, state, resets, run = _db_source_env(isolated_env, monkeypatch)
    state["catalog"] = {}
    assert run().status == "succeeded"
    row = store.get_source_grade(store.get_source("crm").id)
    assert row["detected"] is None and row["findings"] == {"incomplete": "empty"}


def test_database_confirmed_grade_survives(isolated_env, monkeypatch):
    _grades_on(monkeypatch)
    store, state, resets, run = _db_source_env(isolated_env, monkeypatch)
    _db_catalog(state, {"phone": "text"})
    run()
    sid = store.get_source("crm").id
    store.confirm_source_grades({sid: "R"}, by="tester")
    _db_catalog(state, {"id": "bigint"})
    state["next"] = state["catalog"]
    run()
    row = store.get_source_grade(sid)
    assert row["confirmed"] == "R" and row["detected"] == "O"


# --- documents --------------------------------------------------------------------------


def test_documents_flag_on_grades_all_documents_even_when_cached(
    docs_env,
    monkeypatch,
    tmp_path,
):
    _grades_on(monkeypatch)
    settings, store, docs_dir = docs_env
    settings = Settings.from_env()
    (docs_dir / "연락처.md").write_text("# 연락처\n\n담당자 연락처 010-1234-5678 입니다.", "utf-8")
    result = _run(settings, store, docs_dir, _backends(settings))
    sid = store.get_source("hanbit_docs").id
    row = store.get_source_grade(sid)
    assert row["detected"] == "C"
    assert [d["document"] for d in row["findings"]["documents"]] == ["연락처.md"]
    assert "010-1234-5678" not in repr(row) + repr(result.details)

    # a rebuild reads nothing new (cached) but still grades every document
    store.set_detected_grade(sid, "O", {})
    _run(settings, store, docs_dir, _backends(settings))
    assert store.get_source_grade(sid)["detected"] == "C"


def test_documents_flag_off_is_unchanged(docs_env):
    settings, store, docs_dir = docs_env
    (docs_dir / "연락처.md").write_text("전화 010-1234-5678", "utf-8")
    result = _run(settings, store, docs_dir, _backends(settings))
    assert store.get_source_grade(store.get_source("hanbit_docs").id) is None
    reference = _run(
        settings, Store.for_home(settings.home), docs_dir, _backends(settings)
    ).details["read"]
    assert set(result.details["read"]) == set(reference)


def test_documents_detection_failure_never_fails_the_read(
    docs_env,
    monkeypatch,
):
    _grades_on(monkeypatch)
    settings, store, docs_dir = docs_env
    settings = Settings.from_env()
    monkeypatch.setattr(
        source_grading, "grade_documents", lambda d: (_ for _ in ()).throw(ValueError("x"))
    )
    result = _run(settings, Store.for_home(settings.home), docs_dir, _backends(settings))
    assert result.status == "succeeded"
    row = store.get_source_grade(store.get_source("hanbit_docs").id)
    assert row["detected"] is None and row["findings"] == {"incomplete": "failed"}


def test_documents_unreadable_is_not_checked_even_when_the_rest_is_public(docs_env, monkeypatch):
    _grades_on(monkeypatch)
    settings, store, docs_dir = docs_env
    settings = Settings.from_env()
    monkeypatch.delenv("KORDOC_CLI", raising=False)
    monkeypatch.setenv("PATH", "/nonexistent")
    (docs_dir / "공개.md").write_text("# 공개\n\n공개 문서입니다.", "utf-8")
    (docs_dir / "규정.hwp").write_bytes(b"x")
    _run(settings, store, docs_dir, _backends(settings))
    row = store.get_source_grade(store.get_source("hanbit_docs").id)
    assert row["detected"] is None and row["findings"] == {"incomplete": "not_read"}


def test_documents_zero_documents_is_empty(docs_env, monkeypatch):
    _grades_on(monkeypatch)
    settings, store, docs_dir = docs_env
    settings = Settings.from_env()
    for f in docs_dir.glob("*.md"):
        f.write_text("   ", "utf-8")  # reads as no text
    try:
        _run(settings, store, docs_dir, _backends(settings))
    except Exception:  # noqa: BLE001 - the step may refuse an all-empty source
        pass
    row = store.get_source_grade(store.get_source("hanbit_docs").id)
    assert row is None or row["detected"] is None


def test_documents_confirmed_grade_survives(docs_env, monkeypatch):
    _grades_on(monkeypatch)
    settings, store, docs_dir = docs_env
    settings = Settings.from_env()
    secret = docs_dir / "x.md"
    secret.write_text("전화 010-1234-5678", "utf-8")
    _run(settings, store, docs_dir, _backends(settings))
    sid = store.get_source("hanbit_docs").id
    store.confirm_source_grades({sid: "S"}, by="tester")
    secret.write_text("공개 문서", "utf-8")
    _run(settings, store, docs_dir, _backends(settings))
    row = store.get_source_grade(sid)
    assert row["confirmed"] == "S"
    assert [d["document"] for d in row["findings"]["documents"]] == []
