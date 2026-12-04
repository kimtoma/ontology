# SPDX-License-Identifier: MIT
import logging

import duckdb

from ontology import source_grading as sg
from ontology.config import Settings
from ontology.store.db import Store
from ontology.structured import loaders
from ontology.structured.loaders import ColumnPlan, TablePlan


def test_grade_columns_lists_only_non_open_and_keeps_order():
    tables = [
        ("a", [("id", [1, 2]), ("phone", ["x"]), ("note", ["hello"])]),
        ("b", [("contact", ["a@example.com", "b@example.com"]), ("n", [1])]),
    ]
    grade, findings = sg.grade_columns(tables)
    assert grade == "C"
    cols = findings["columns"]
    assert [(c["table"], c["column"], c["rule"]) for c in cols] == [
        ("a", "phone", "phone"),
        ("b", "contact", "email"),
    ]
    assert all(c["grade"] == "C" for c in cols)
    assert set(cols[0]) == {"table", "column", "grade", "rule"}


def test_grade_columns_empty_is_open():
    assert sg.grade_columns([]) == ("O", {"columns": []})
    assert sg.grade_columns([("t", [("id", [1])])]) == ("O", {"columns": []})


def test_grade_columns_grades_original_header_then_loaded_name():
    tables = [("t", [("jeonhwabeonho", ["x"]), ("phone", ["x"]), ("n", ["x"])])]
    grade, findings = sg.grade_columns(tables, originals={("t", "jeonhwabeonho"): "phone"})
    assert grade == "C"
    assert [c["column"] for c in findings["columns"]] == ["jeonhwabeonho", "phone"]


def test_grade_documents():
    docs = [
        ("a.md", "public text only"),
        ("b.md", "call 010-1234-5678 today"),
        ("c.md", "Confidential: do not share"),
    ]
    grade, findings = sg.grade_documents(docs)
    assert grade == "C"
    assert [d["document"] for d in findings["documents"]] == ["b.md", "c.md"]
    assert all(set(d) == {"document", "grade", "rules"} for d in findings["documents"])
    assert sg.grade_documents([]) == ("O", {"documents": []})


def _store(isolated_env):
    return Store.for_home(Settings.from_env().home)


def test_record_stores_and_failure_is_swallowed(isolated_env, caplog):
    store = _store(isolated_env)
    src = store.add_source(name="s", kind="files", locator="/x")
    sg.record(store, src.id, lambda: ("C", {"columns": []}), what="s")
    assert store.get_source_grade(src.id)["detected"] == "C"

    other = store.add_source(name="o", kind="files", locator="/y")

    def boom():
        raise RuntimeError("secret-cell-value 010-1234-5678")

    with caplog.at_level(logging.WARNING):
        sg.record(store, other.id, boom, what="o")
    assert store.get_source_grade(other.id)["findings"] == {"incomplete": "failed"}
    assert "o" in caplog.text and "secret-cell-value" not in caplog.text
    assert "010-1234-5678" not in caplog.text


def test_record_swallows_store_errors(isolated_env):
    store = _store(isolated_env)
    src = store.add_source(name="s", kind="files", locator="/x")
    sg.record(store, src.id, lambda: ("bogus", {}), what="s")  # invalid grade: ValueError
    assert store.get_source_grade(src.id)["findings"] == {"incomplete": "failed"}


def test_record_incomplete_stores_the_reason(isolated_env):
    store = _store(isolated_env)
    src = store.add_source(name="s", kind="files", locator="/x")
    for reason in ("not_read", "empty", "failed"):

        def detect(reason=reason):
            raise sg.Incomplete(reason)

        sg.record(store, src.id, detect, what="s")
        row = store.get_source_grade(src.id)
        assert row["detected"] is None and row["findings"] == {"incomplete": reason}


def test_failed_recheck_replaces_an_older_detected_grade(isolated_env):
    store = _store(isolated_env)
    src = store.add_source(name="s", kind="files", locator="/x")
    sg.record(store, src.id, lambda: ("O", {"columns": []}), what="s")
    assert store.get_source_grade(src.id)["detected"] == "O"

    def boom():
        raise RuntimeError("x")

    sg.record(store, src.id, boom, what="s")
    assert store.get_source_grade(src.id)["detected"] is None


def test_record_swallows_a_failing_incomplete_write(isolated_env, caplog):
    class Broken:
        def set_detected_grade(self, *a):
            raise ValueError("x")

        def set_detection_incomplete(self, *a):
            raise OSError("db locked")

    with caplog.at_level(logging.WARNING):
        sg.record(Broken(), "id", lambda: ("O", {}), what="s")
    assert "s" in caplog.text


def _plan(name, cols, sql):
    return TablePlan(
        name=name,
        source_file="f.csv",
        sheet=None,
        columns=[ColumnPlan(c, c, "VARCHAR", "text") for c in cols],
        select_sql=sql,
    )


def test_sample_tables_calls_back_per_table_with_limit():
    duck = duckdb.connect()
    plans = [
        _plan("t1", ["a", "b"], "SELECT i AS a, i * 2 AS b FROM range(5000) t(i)"),
        _plan("t2", ["c"], "SELECT 'x' AS c"),
    ]
    seen = []
    loaders.sample_tables(plans, duck, 1000, lambda n, cols, rows: seen.append((n, cols, rows)))
    assert [(n, cols) for n, cols, _ in seen] == [("t1", ["a", "b"]), ("t2", ["c"])]
    assert len(seen[0][2]) == 1000 and seen[1][2] == [("x",)]


def test_sample_rows_constant():
    assert sg.SAMPLE_ROWS == 1000


# --- snapshot grades -----------------------------------------------------------------------


def test_snapshot_source_grades():
    assert sg.snapshot_source_grades(
        [{"name": "a", "grade": "S"}, {"name": "b", "grade": "R"}]
    ) == {
        "a": "S",
        "b": "R",
    }
    assert sg.snapshot_source_grades([{"name": "a"}, {"name": "b"}]) is None
    assert sg.snapshot_source_grades([]) is None
    assert sg.snapshot_source_grades([{"name": "a", "grade": "C"}, {"name": "b"}]) == {"a": "C"}


def _model():
    from ontology.ontology.model import MergedOntology, OClass, OIndividual, OMerge

    def cls(local, structured="", documents=""):
        return OClass(
            local=local,
            label=local,
            source="structured",
            structured_source=structured,
            documents_source=documents,
        )

    model = MergedOntology(name="m", base="http://x/")
    model.classes = {
        "Plain": cls("Plain", structured="db"),
        "Folded": cls("Folded", structured="db", documents="d1"),
        "Missing": cls("Missing", structured="ghost"),
        "Orphan": cls("Orphan"),
    }
    model.individuals = {
        "ind": OIndividual(local="ind", label="i", type="Concept", kind="x", documents_source="d2")
    }
    model.merges = [
        OMerge("c1", "c1", "k", "Folded", None, documents_source="d1"),
        OMerge("c2", "c2", "k", "Folded", None, documents_source="d2"),
        OMerge("c3", "c3", "k", "Plain", None, documents_source=""),
    ]
    return model


def test_concept_grades():
    got = sg.concept_grades(_model(), {"db": "O", "d1": "S", "d2": "C"})
    assert got == {"Plain": "O", "Folded": "C", "Missing": "R", "Orphan": "R", "ind": "C"}


def test_concept_grades_unknown_source_is_restricted():
    got = sg.concept_grades(_model(), {"db": "O"})
    assert got["Plain"] == "O" and got["Folded"] == "R" and got["ind"] == "R"


def test_snapshot_sources_grades_only_when_asked(isolated_env):
    from ontology.engine import build as bj

    store = _store(isolated_env)
    a = store.add_source(name="a", kind="files", locator="/a")
    b = store.add_source(name="b", kind="files", locator="/b")
    c = store.add_source(name="c", kind="files", locator="/c")
    store.set_detected_grade(a.id, "C", {})
    store.confirm_source_grades({a.id: "S"}, by="t")
    store.set_detected_grade(b.id, "C", {})  # detected, never confirmed; c has no row
    model = _model()
    plain = bj.snapshot_sources(store, [a, b, c], model)
    assert all("grade" not in e for e in plain)
    assert {frozenset(e) for e in plain} == {
        frozenset({"name", "kind", "source_kind", "included", "counts", "database"})
    }
    graded = bj.snapshot_sources(store, [a, b, c], model, with_grades=True)
    assert [e["grade"] for e in graded] == ["S", "R", "R"]
    assert [{k: v for k, v in e.items() if k != "grade"} for e in graded] == plain
