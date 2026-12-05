# SPDX-License-Identifier: MIT
"""Source profiles: statistics, the storage filter, the response-time rule, the loader hook
and the store. A cell value must never leave the two places the design allows."""

import logging
import sqlite3

import duckdb
import pytest

from ontology import source_profiles
from ontology.config import Settings
from ontology.engine import jobs
from ontology.store.db import MIGRATIONS, Store
from ontology.structured import loaders
from ontology.structured.loaders import LoadReport, TableReport
from tests.test_jobs import (
    _service_reachable,  # noqa: F401 - autouse fixture
    build,
)
from tests.test_jobs import env as jobs_src  # noqa: F401 - fixture

SECRET_EMAIL = "kim.secret@example.com"
SECRET_NAME = "Zebediah-Quillfeather-Secret"
SECRET_TEXT = "TOPSECRET-" + "x" * 60


@pytest.fixture
def env(jobs_src):  # noqa: F811
    return jobs_src


def _csv(tmp_path, rows=40):
    lines = ["id,age,joined,kind,note,이메일,담당자,payload"]
    for i in range(rows):
        email = SECRET_EMAIL if i % 2 else f"u{i}@example.com"
        age = "" if i % 10 == 0 else str(20 + i % 7)
        kind = "alpha" if i % 2 else "beta"
        note = SECRET_TEXT + str(i) if i == 3 else f"note-{i}"
        lines.append(
            f'{i},{age},2024-01-{1 + i % 28:02d},{kind},{note},{email},{SECRET_NAME}{i},"{{""a"": {i}}}"'
        )
    path = tmp_path / "people.csv"
    path.write_text("\n".join(lines) + "\n")
    return path


def _plans(path):
    duck = duckdb.connect()
    plans = loaders.read_tables([path], duck, [])
    return plans, duck


def _profile(path, **kw):
    plans, duck = _plans(path)
    try:
        return source_profiles.profile_tables(plans, duck, **kw)
    finally:
        duck.close()


def test_statistics_on_a_typed_fixture(tmp_path):
    profile, lineage = _profile(_csv(tmp_path))
    t = profile["tables"]["people"]
    assert t["rows"] == 40
    cols = t["columns"]
    assert cols["id"]["nulls"] == 0 and cols["id"]["distinct"] in range(38, 43)
    assert (cols["id"]["min"], cols["id"]["max"]) == (0, 39)
    assert cols["age"]["nulls"] == 4
    assert cols["age"]["min"] == 20 and cols["age"]["max"] == 26
    assert cols["joined"]["min"] == "2024-01-01" and cols["joined"]["max"] == "2024-01-28"
    assert cols["kind"]["distinct"] == 2
    assert {x["value"]: x["count"] for x in cols["kind"]["top"]} == {"alpha": 20, "beta": 20}
    assert "min" not in cols["kind"] and "max" not in cols["kind"]
    assert "top" not in cols["id"] and "top" not in cols["note"]
    assert "top" not in cols["joined"]
    assert "min" not in cols["payload"] and "top" not in cols["payload"]
    assert lineage["tables"]["people"]["origin"] == {"kind": "file", "file": "people.csv"}
    assert lineage["tables"]["people"]["columns"]["이메일"] == {}


def test_json_column_has_no_min_max(tmp_path):
    path = tmp_path / "j.jsonl"
    path.write_text('{"p": {"a": "%s"}, "n": 1}\n' % SECRET_NAME * 4)
    cols = _profile(path)[0]["tables"]["j"]["columns"]
    assert cols["p"]["type"] == "jsonb" and not {"min", "max"} & set(cols["p"])
    assert cols["n"]["min"] == 1


def test_storage_filter(tmp_path):
    cols = _profile(_csv(tmp_path))[0]["tables"]["people"]["columns"]
    email = cols["이메일"]
    assert email["masked"] == "rule" and email["rule"]
    assert not {"min", "max", "top"} & set(email)
    assert email["nulls"] == 0 and email["distinct"] > 0  # counts stay
    name = cols["담당자"]
    assert not {"min", "max", "top"} & set(name)
    assert not {"min", "max"} & set(cols["note"])


def test_values_are_cut_to_40_chars(tmp_path):
    path = tmp_path / "t.csv"
    path.write_text("k\n" + ("y" * 90 + "\n") * 6)
    cols = _profile(path)[0]["tables"]["t"]["columns"]
    assert cols["k"]["top"] == [{"value": "y" * 40, "count": 6}]


def test_xlsx_sheet_lineage_and_original_header(tmp_path):
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Sheet One"
    ws.append(["Total Amount", "x"])
    for i in range(4):
        ws.append([i, "a"])
    path = tmp_path / "book.xlsx"
    wb.save(path)
    profile, lineage = _profile(path)
    (name,) = profile["tables"]
    origin = lineage["tables"][name]["origin"]
    assert origin["kind"] == "sheet" and origin["sheet"] == "Sheet One"
    assert origin["file"] == "book.xlsx"
    assert lineage["tables"][name]["columns"]["total_amount"] == {"original": "Total Amount"}
    assert profile["tables"][name]["rows"] == 4


def test_secrets_never_leave_the_two_allowed_places(tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    profile, lineage = _profile(_csv(tmp_path))
    text = repr(profile) + repr(lineage)
    for secret in (SECRET_EMAIL, SECRET_NAME, SECRET_TEXT[:20], "u2@example.com"):
        assert secret not in text
    assert SECRET_EMAIL not in caplog.text and SECRET_NAME not in caplog.text


def test_failure_logs_the_class_only_and_never_raises(tmp_path, caplog):
    plans, duck = _plans(_csv(tmp_path))
    caplog.set_level(logging.DEBUG)

    class Boom:
        def execute(self, sql):
            raise RuntimeError(f"Conversion error near {SECRET_EMAIL}")

        def interrupt(self):
            pass

    profile, _ = source_profiles.profile_tables(plans, Boom())
    assert profile["tables"]["people"] == {"skipped": "failed"}
    assert SECRET_EMAIL not in caplog.text and "RuntimeError" in caplog.text
    assert SECRET_EMAIL not in repr(profile)


def test_timeout_is_recorded(tmp_path):
    plans, duck = _plans(_csv(tmp_path))
    profile, _ = source_profiles.profile_tables(plans, duck, budget=-1)
    assert profile["tables"]["people"] == {"skipped": "timeout"}


def test_record_never_raises(caplog):
    class Bad:
        def set_source_profile(self, *a):
            raise sqlite3.OperationalError(SECRET_EMAIL)

    source_profiles.record(Bad(), "id", {}, {}, what="x")
    assert SECRET_EMAIL not in caplog.text


# --- response-time rule ------------------------------------------------------------------


def _masks(view, table="people"):
    return {c["name"]: c.get("masked") for c in view[table]["columns"]}


def test_visible_unconfirmed_masks_everything(tmp_path):
    profile = _profile(_csv(tmp_path))[0]
    for row in (None, {"detected": "O", "confirmed": None}):
        view = source_profiles.visible(profile, row)
        assert set(_masks(view).values()) == {"unconfirmed", "rule"}
        assert _masks(view)["이메일"] == "rule"
        for c in view["people"]["columns"]:
            assert not {"min", "max", "top"} & set(c)
            assert {"type", "nulls", "distinct"} <= set(c)
    assert view["people"]["rows"] == 40


def test_visible_confirmed_c_is_masked_by_grade(tmp_path):
    profile = _profile(_csv(tmp_path))[0]
    view = source_profiles.visible(profile, {"confirmed": "C"})
    masks = _masks(view)
    assert masks["kind"] == "grade" and masks["이메일"] == "rule"
    assert [c for c in view["people"]["columns"] if c["name"] == "kind"][0]["grade"] == "C"
    assert SECRET_EMAIL not in repr(view)


@pytest.mark.parametrize("grade", ["O", "S"])
def test_visible_confirmed_o_s_shows_allowed_values(tmp_path, grade):
    profile = _profile(_csv(tmp_path))[0]
    view = source_profiles.visible(profile, {"confirmed": grade})
    by = {c["name"]: c for c in view["people"]["columns"]}
    assert by["kind"]["top"] and by["age"]["min"] == 20 and "masked" not in by["kind"]
    assert by["이메일"]["masked"] == "rule" and "top" not in by["이메일"]
    assert by["이메일"]["nulls"] == 0


def test_visible_skipped_table():
    view = source_profiles.visible({"tables": {"t": {"skipped": "timeout"}}}, None)
    assert view["t"] == {"rows": None, "columns": [], "skipped": "timeout"}


# --- loader hook and build step ----------------------------------------------------------


def _real_loader(monkeypatch, calls=None, raise_in_profile=False):
    def fake_load(files, pg_database, settings, *, on_sample=None, on_profile=None, **kw):
        if calls is not None:
            calls.append(on_profile)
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
            loaders.sample_tables(plans, duck, kw.get("sample_rows", 1000), on_sample)
        if on_profile is not None:
            try:
                on_profile(plans, duck)
            except Exception:  # noqa: BLE001 - the real loader swallows it too
                pass
        duck.close()
        return report

    monkeypatch.setattr("ontology.structured.loaders.load_files_to_postgres", fake_load)


def test_on_flag_stores_profile_without_leaking(env, monkeypatch, tmp_path, caplog):
    monkeypatch.setenv("ONTOLOGY_DATA_GRADES", "1")
    caplog.set_level(logging.DEBUG)
    settings, store, client, calls = env
    _csv(tmp_path / "files")
    _real_loader(monkeypatch)
    result = jobs.run_structured(
        "demo", settings=Settings.from_env(), store=store, client=client, resume=False
    )
    row = store.get_source_profile(store.get_source("demo").id)
    assert row["profile"]["tables"]["people"]["rows"] == 40
    assert row["lineage"]["tables"]["people"]["origin"]["file"] == "people.csv"
    stored = repr(row)
    for secret in (SECRET_EMAIL, SECRET_NAME, SECRET_TEXT[:20]):
        assert secret not in stored
        assert secret not in repr(result.details)
        assert secret not in caplog.text
    assert set(result.details["load"]) - {"seconds"} == {
        "report",
        "tables",
        "rows",
        "schema_changes",
        "dropped_tables",
        "invalidated",
    }


def test_off_flag_gives_no_hook_no_row(env, monkeypatch):
    settings, store, client, calls = env
    seen = []
    _real_loader(monkeypatch, seen)
    result = build(env)
    assert seen == [None]
    assert store.get_source_profile(store.get_source("demo").id) is None
    assert set(result.details["load"]) - {"seconds"} == {
        "report",
        "tables",
        "rows",
        "schema_changes",
        "dropped_tables",
        "invalidated",
    }


def test_profile_failure_never_fails_the_build(env, monkeypatch, tmp_path):
    monkeypatch.setenv("ONTOLOGY_DATA_GRADES", "1")
    settings, store, client, calls = env
    _real_loader(monkeypatch)

    def boom(*a, **k):
        raise RuntimeError(SECRET_EMAIL)

    monkeypatch.setattr(source_profiles, "profile_tables", boom)
    result = jobs.run_structured(
        "demo", settings=Settings.from_env(), store=store, client=client, resume=False
    )
    assert result.status == "succeeded" if hasattr(result, "status") else True
    assert store.get_source_profile(store.get_source("demo").id) is None


def test_real_loader_swallows_on_profile_errors(monkeypatch, tmp_path, caplog):
    """The real load_files_to_postgres wraps the callback (Postgres bits stubbed out)."""
    import contextlib

    from ontology.engine import pg

    class Conn:
        def execute(self, *a, **k):
            return self

        def fetchall(self):
            return []

        @contextlib.contextmanager
        def transaction(self):
            yield

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(pg, "connect", lambda *a, **k: Conn())
    monkeypatch.setattr(loaders, "ensure_database", lambda *a: False)
    monkeypatch.setattr(loaders, "assert_source_database", lambda s, d: d)
    monkeypatch.setattr(loaders, "existing_schema", lambda conn: {})
    monkeypatch.setattr(loaders, "write_tables", lambda plans, duck, conn: [])
    monkeypatch.setattr(loaders, "owned_tables", lambda conn: [])
    caplog.set_level(logging.DEBUG)

    def bad(plans, duck):
        raise ValueError(SECRET_EMAIL)

    report = loaders.load_files_to_postgres(
        [_csv(tmp_path)], "ontology_src_x", Settings.from_env(), on_profile=bad
    )
    assert report.pg_database == "ontology_src_x"
    assert "ValueError" in caplog.text and SECRET_EMAIL not in caplog.text


# --- store -------------------------------------------------------------------------------


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "ontology.db")


def test_store_roundtrip_overwrite_and_cascade(store, tmp_path):
    src = store.add_source(name="a", kind="files", locator="{}")
    assert store.get_source_profile(src.id) is None
    store.set_source_profile(src.id, {"tables": {"t": {"rows": 1}}}, {"tables": {}})
    store.set_source_profile(src.id, {"tables": {"t": {"rows": 2}}}, {"tables": {"t": {}}})
    row = store.get_source_profile(src.id)
    assert row["profile"]["tables"]["t"]["rows"] == 2 and row["profiled_at"]
    store.delete_source(src.id)
    with sqlite3.connect(tmp_path / "ontology.db") as conn:
        assert conn.execute("SELECT count(*) FROM source_profiles").fetchone()[0] == 0


def test_v20_database_upgrades_and_keeps_data(store, tmp_path):
    assert MIGRATIONS[-1][0] == 21
    src = store.add_source(name="a", kind="files", locator="{}")
    with sqlite3.connect(tmp_path / "ontology.db") as conn:
        conn.execute("DROP TABLE source_profiles")
        conn.execute("DELETE FROM schema_version WHERE version >= 21")
    assert store.migrate() == 21
    assert store.migrate() == 21
    assert store.get_source("a").id == src.id
    assert store.get_source_profile(src.id) is None
    store.set_source_profile(src.id, {"tables": {}}, None)
    assert store.get_source_profile(src.id)["lineage"] is None
