# SPDX-License-Identifier: MIT
"""Source grades: schema v19, the setting and the store functions."""

from __future__ import annotations

import sqlite3

import pytest

from ontology.config import Settings
from ontology.store.db import MIGRATIONS, Store


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "ontology.db")


def _src(store, name="a"):
    return store.add_source(name=name, kind="files", locator="{}")


def test_setting_defaults_off_and_reads_env(monkeypatch, tmp_path):
    monkeypatch.setenv("ONTOLOGY_ENV_FILE", str(tmp_path / "none.env"))
    monkeypatch.delenv("ONTOLOGY_DATA_GRADES", raising=False)
    assert Settings.from_env().data_grades is False
    for raw in ("1", "true"):
        monkeypatch.setenv("ONTOLOGY_DATA_GRADES", raw)
        assert Settings.from_env().data_grades is True
    monkeypatch.setenv("ONTOLOGY_DATA_GRADES", "0")
    assert Settings.from_env().data_grades is False


def test_fresh_store_has_the_grades_table(store, tmp_path):
    assert MIGRATIONS[-1][0] >= 19 and store.schema_version() == MIGRATIONS[-1][0]
    with sqlite3.connect(tmp_path / "ontology.db") as conn:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(source_grades)")}
    assert cols == {
        "source_id",
        "detected_grade",
        "findings_json",
        "detected_at",
        "confirmed_grade",
        "confirmed_by",
        "confirmed_at",
    }


def test_v18_database_upgrades_and_keeps_data(store, tmp_path):
    src = _src(store)
    with sqlite3.connect(tmp_path / "ontology.db") as conn:
        conn.execute("DROP TABLE source_grades")
        conn.execute("DELETE FROM schema_version WHERE version >= 19")
    assert store.migrate() == MIGRATIONS[-1][0]
    assert store.migrate() == MIGRATIONS[-1][0]  # idempotent
    assert store.get_source("a").id == src.id
    assert store.get_source_grade(src.id) is None


def test_get_is_none_before_any_write(store):
    assert store.get_source_grade(_src(store).id) is None


def test_detected_round_trip_with_korean_findings(store):
    src = _src(store)
    findings = {"pii": ["주민등록번호"], "count": 3}
    store.set_detected_grade(src.id, "C", findings)
    row = store.get_source_grade(src.id)
    assert row["detected"] == "C" and row["findings"] == findings
    assert row["detected_at"] and row["confirmed"] is None and row["confirmed_by"] is None


def test_confirmed_grade_survives_a_new_detection(store):
    src = _src(store)
    store.set_detected_grade(src.id, "C", {"a": 1})
    store.confirm_source_grades({src.id: "S"}, by="owner@example.com")
    before = store.get_source_grade(src.id)
    store.set_detected_grade(src.id, "O", {"b": 2})
    after = store.get_source_grade(src.id)
    assert after["detected"] == "O" and after["findings"] == {"b": 2}
    for key in ("confirmed", "confirmed_by", "confirmed_at"):
        assert after[key] == before[key]
    assert after["confirmed"] == "S" and after["confirmed_by"] == "owner@example.com"


def test_confirm_leaves_detection_untouched(store):
    src = _src(store)
    store.set_detected_grade(src.id, "O", {"k": "값"})
    before = store.get_source_grade(src.id)
    store.confirm_source_grades({src.id: "C"}, by="x")
    after = store.get_source_grade(src.id)
    for key in ("detected", "findings", "detected_at"):
        assert after[key] == before[key]
    assert after["confirmed"] == "C"


def test_confirm_batch_returns_previous_values(store):
    a, b = _src(store, "a"), _src(store, "b")
    assert store.confirm_source_grades({a.id: "S"}, by="u") == {a.id: None}
    prev = store.confirm_source_grades({a.id: "R", b.id: "O"}, by="v")
    assert prev == {a.id: "S", b.id: None}
    row = store.get_source_grade(a.id)
    assert row["confirmed"] == "R" and row["confirmed_by"] == "v"
    assert store.confirm_source_grades({}, by="u") == {}


def test_invalid_grade_in_a_batch_writes_nothing(store):
    a, b = _src(store, "a"), _src(store, "b")
    with pytest.raises(ValueError):
        store.confirm_source_grades({a.id: "C", b.id: "X"}, by="u")
    assert store.get_source_grade(a.id) is None and store.get_source_grade(b.id) is None


def test_invalid_detected_grade_raises(store):
    src = _src(store)
    with pytest.raises(ValueError):
        store.set_detected_grade(src.id, "X", {})
    assert store.get_source_grade(src.id) is None


def test_delete_source_removes_its_grade(store, tmp_path):
    src = _src(store)
    store.set_detected_grade(src.id, "C", {})
    store.delete_source(src.id)
    with sqlite3.connect(tmp_path / "ontology.db") as conn:
        assert conn.execute("SELECT count(*) FROM source_grades").fetchone()[0] == 0


def test_list_source_grades_is_project_scoped(store):
    other = store.create_project("beta")
    mine = _src(store)
    theirs = other.add_source(name="b", kind="files", locator="{}")
    _src(store, "nograde")
    store.set_detected_grade(mine.id, "O", {})
    store.set_detected_grade(theirs.id, "S", {})
    assert set(store.list_source_grades()) == {mine.id}
    assert set(other.list_source_grades()) == {theirs.id}
    assert other.list_source_grades()[theirs.id]["detected"] == "S"


def test_detection_incomplete_replaces_detected_and_keeps_confirmed(store):
    src = _src(store)
    store.set_detected_grade(src.id, "C", {"columns": [{"x": 1}]})
    store.confirm_source_grades({src.id: "S"}, by="o")
    store.set_detection_incomplete(src.id, "failed")
    row = store.get_source_grade(src.id)
    assert row["detected"] is None and row["findings"] == {"incomplete": "failed"}
    assert row["detected_at"] and row["confirmed"] == "S" and row["confirmed_by"] == "o"


def test_detection_incomplete_creates_a_row(store):
    src = _src(store)
    store.set_detection_incomplete(src.id, "empty")
    row = store.get_source_grade(src.id)
    assert row["detected"] is None and row["findings"] == {"incomplete": "empty"}
    assert row["confirmed"] is None


def test_confirm_uses_an_immediate_transaction(store, monkeypatch):
    src = _src(store)
    used = []
    original = store._immediate

    def spy():
        used.append(1)
        return original()

    monkeypatch.setattr(store, "_immediate", spy)
    store.confirm_source_grades({src.id: "S"}, by="u")
    assert used
