# SPDX-License-Identifier: MIT
"""``GET /sources/{name}/profile`` and ``onto source profile``: the response-time rule for every
role, concepts per column from the served snapshot, inferred and declared references, database
and documents sources, file names only, no secret in an error body."""

from __future__ import annotations

import json

import duckdb
import pytest
from typer.testing import CliRunner

from ontology import source_profiles
from ontology.cli import app as cli_app
from ontology.ontology import model as m
from ontology.store import accounts as acc
from ontology.structured import loaders
from tests.test_permissions import BETA, Env

runner = CliRunner()
SECRET = "kim.secret@example.com"
SECRET_KIND = "alpha-visible"


@pytest.fixture(autouse=True)
def _fast(monkeypatch):
    from ontology.engine import jobs

    monkeypatch.setattr(acc, "PBKDF2_ROUNDS", 1000)
    monkeypatch.setattr(acc, "_DUMMY_HASH", None)
    monkeypatch.setattr(jobs, "_APPLIED_ENV", jobs._APPLIED_ENV)


@pytest.fixture
def env(isolated_env, monkeypatch):
    e = Env(monkeypatch, ONTOLOGY_DATA_GRADES="1")
    # these tests read profiles of Restricted (unconfirmed) data as the admin: clear them for it
    e.accounts.set_clearance(e.users["admin@example.com"].id, "R")
    return e


def _files_source(env, tmp_path, name="hanbit"):
    """A files source with a real profile (people with a secret e-mail column, teams)."""
    (tmp_path / "people.csv").write_text(
        "id,team_id,kind,이메일\n"
        + "".join(
            f"{i},{i % 2},{SECRET_KIND if i % 2 else 'beta'},{SECRET if i % 2 else f'u{i}@x.org'}\n"
            for i in range(40)
        )
    )
    (tmp_path / "teams.csv").write_text("id,name\n0,red\n1,blue\n")
    src = env.beta.add_source(name=name, kind="files", locator=json.dumps({"path": str(tmp_path)}))
    duck = duckdb.connect()
    plans = loaders.read_tables(sorted(tmp_path.glob("*.csv")), duck, [])
    profile, lineage = source_profiles.profile_tables(plans, duck)
    duck.close()
    env.beta.set_source_profile(src.id, profile, lineage)
    return src, profile, lineage


def _model(*, extra_concept=True, label="계약"):
    cls = m.OClass
    prop = m.OProperty
    model = m.MergedOntology(name="x", base="http://x/")
    model.classes = {
        "term-t1": cls("term-t1", "Persons", "structured", term_id="t1"),
        "term-t2": cls("term-t2", "Teams", "structured", term_id="t2"),
        "concept-c1": cls("concept-c1", label, "document", kind="entity"),
        "concept-c2": cls("concept-c2", "분류", "document", kind="metric"),
        "concept-c3": cls("concept-c3", "제안", "document", kind="rule"),
    }
    model.properties = {
        "attr-a1": prop(
            "attr-a1",
            "datatype",
            "kind",
            "term-t1",
            "LITERAL",
            "structured",
            source_column="public.people.kind",
            owner="hanbit",
        ),
        "attr-a9": prop(
            "attr-a9",
            "datatype",
            "id",
            "term-t2",
            "LITERAL",
            "structured",
            source_column="public.teams.id",
            owner="hanbit",
        ),
        "attr-other": prop(
            "attr-other",
            "datatype",
            "kind",
            "term-t2",
            "LITERAL",
            "structured",
            source_column="public.people.kind",
            owner="another-source",
        ),
        "fk-a9-0": prop(
            "fk-a9-0",
            "object",
            "team_id refers to Teams",
            "term-t1",
            "term-t2",
            "semantic_fk",
            source_column="public.people.team_id",
            owner="hanbit",
        ),
    }
    if extra_concept:
        model.merges = [m.OMerge("concept-c1", label, "entity", "term-t1", 0.9)]
        model.axioms = [
            m.OAxiom("concept-c2", "subclass_of", "term-t1", "alignment", accepted=True),
            m.OAxiom("concept-c3", "related", "term-t1", "alignment", accepted=False),
        ]
    return model


def _save(env, model):
    run = env.beta.create_run(kind="apply", source_id=None)
    env.beta.update_run(run.id, status="succeeded")
    return env.beta.save_snapshot(run.id, model)


def _get(client, name="hanbit"):
    return client.get(f"{BETA}/sources/{name}/profile")


def _owner(env):
    if not hasattr(env, "_owner"):
        env._owner = env.client("owner@example.com", role="owner")
        # classifying a source needs clearance for its current grade (unconfirmed = R)
        env.accounts.set_clearance(env.users["owner@example.com"].id, "R")
    return env._owner


def _confirm(env, name, grade):
    resp = _owner(env).put(f"{BETA}/sources/grades", json={"grades": {name: grade}})
    assert resp.status_code == 200, resp.text


def _col(body, table, name):
    t = next(t for t in body["tables"] if t["name"] == table)
    return next(c for c in t["columns"] if c["name"] == name)


def test_off_unlocks_schema_and_redacts_raw_values(isolated_env, monkeypatch, tmp_path):
    off = Env(monkeypatch, ONTOLOGY_DATA_GRADES="0")
    missing = off.admin.get(f"{BETA}/sources/x/profile")
    assert missing.status_code == 404 and missing.json()["error"] == "unknown_source"
    _files_source(off, tmp_path, name="hr")
    resp = off.admin.get(f"{BETA}/sources/hr/profile")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert "grade" not in body
    assert body["source"] == "hr" and body["tables"]
    kind = _col(body, "people", "kind")
    assert kind["type"] == "text" and kind["distinct"] == 2
    assert "top" not in kind and "min" not in kind and "max" not in kind
    assert kind["masked"] == "unconfirmed"
    assert SECRET not in json.dumps(body) and SECRET_KIND not in json.dumps(body)


def test_unknown_source_is_404(env):
    resp = _get(env.admin, "nope")
    assert resp.status_code == 404 and resp.json()["error"] == "unknown_source"


def test_unconfirmed_masks_values_for_every_role_and_confirmed_s_shows_them(env, tmp_path):
    _files_source(env, tmp_path)
    viewer = env.client("viewer@example.com", role="viewer")
    owner = _owner(env)
    for email in ("viewer@example.com", "owner@example.com"):  # roles, not clearance, differ here
        env.accounts.set_clearance(env.users[email].id, "R")
    answers = [_get(c).json() for c in (viewer, owner, env.admin)]
    assert answers[0] == answers[1] == answers[2]
    body = answers[0]
    kind = _col(body, "people", "kind")
    assert kind["masked"] == "unconfirmed" and "top" not in kind and "min" not in kind
    assert kind["type"] == "text" and kind["distinct"] == 2  # counts are always shown
    assert SECRET not in json.dumps(body) and SECRET_KIND not in json.dumps(body)
    _confirm(env, "hanbit", "S")  # no rebuild
    after = {c: _get(c).json() for c in (viewer, owner)}
    assert after[viewer] == after[owner]
    shown = _col(after[viewer], "people", "kind")
    assert "masked" not in shown
    assert {t["value"] for t in shown["top"]} == {SECRET_KIND, "beta"}
    ident = _col(after[viewer], "people", "team_id")
    assert (ident["min"], ident["max"]) == (0, 1)
    assert "min" not in _col(after[viewer], "people", "id")  # identifier-like integer
    mail = _col(after[viewer], "people", "이메일")  # the storage filter still wins
    assert mail["masked"] == "rule" and mail["rule"] == "email" and "top" not in mail
    assert SECRET not in json.dumps(after[viewer])


def test_confirmed_c_is_masked_by_grade(env, tmp_path):
    _files_source(env, tmp_path)
    _confirm(env, "hanbit", "C")
    body = _get(env.admin).json()
    kind = _col(body, "people", "kind")
    assert kind["masked"] == "grade" and kind["grade"] == "C" and "top" not in kind


def test_files_source_body_shape_and_no_absolute_path(env, tmp_path):
    _files_source(env, tmp_path)
    body = _get(env.admin).json()
    assert body["source"] == "hanbit" and body["kind"] == "files"
    assert body["grade"]["effective"] == "R"
    people = next(t for t in body["tables"] if t["name"] == "people")
    assert people["rows"] == 40 and people["derived_from"] == []
    assert people["origin"] == {"kind": "file", "file": "people.csv"}
    assert str(tmp_path) not in json.dumps(body) and "/" not in json.dumps(
        {"tables": [t["origin"] for t in body["tables"]]}
    )
    assert all("concepts" in c for t in body["tables"] for c in t["columns"])


def test_original_header_is_merged_by_column_name(env, tmp_path):
    (tmp_path / "t.csv").write_text("Total Amount,id\n1,1\n")
    src = env.beta.add_source(name="amt", kind="files", locator=json.dumps({"path": str(tmp_path)}))
    duck = duckdb.connect()
    plans = loaders.read_tables([tmp_path / "t.csv"], duck, [])
    env.beta.set_source_profile(src.id, *source_profiles.profile_tables(plans, duck))
    duck.close()
    col = _col(_get(env.admin, "amt").json(), "t", "total_amount")
    assert col["original"] == "Total Amount"


def test_concepts_per_column_from_a_term_a_merge_and_an_alignment(env, tmp_path):
    _files_source(env, tmp_path)
    _save(env, _model())
    body = _get(env.admin).json()
    concepts = _col(body, "people", "kind")["concepts"]
    assert concepts == [
        {"id": "term-t1", "label": "Persons", "kind": "term"},
        {"id": "concept-c1", "label": "계약", "kind": "entity"},  # folded into the Term
        {"id": "concept-c2", "label": "분류", "kind": "metric"},  # accepted alignment
    ]  # the unaccepted proposal (c3) and the other source's attribute are not listed
    assert _col(body, "people", "id")["concepts"] == []
    assert _col(body, "teams", "id")["concepts"] == [
        {"id": "term-t2", "label": "Teams", "kind": "term"}
    ]


def test_no_snapshot_gives_empty_concepts(env, tmp_path):
    _files_source(env, tmp_path)
    body = _get(env.admin).json()
    assert all(c["concepts"] == [] for t in body["tables"] for c in t["columns"])


def test_inferred_reference_is_merged_unless_a_declared_one_exists(env, tmp_path):
    src, profile, lineage = _files_source(env, tmp_path)
    _save(env, _model())
    ref = _col(_get(env.admin).json(), "people", "team_id")["references"]
    assert ref == {"table": "teams", "column": "id", "inferred": True}
    lineage["tables"]["people"]["columns"]["team_id"]["references"] = {
        "table": "teams",
        "column": "name",
    }
    env.beta.set_source_profile(src.id, profile, lineage)
    ref = _col(_get(env.admin).json(), "people", "team_id")["references"]
    assert ref == {"table": "teams", "column": "name"}


def test_real_snapshot_shape_fk_origin_is_not_an_attribute(env, tmp_path):
    """Trimmed from a real snapshot: uuid ids, the FK column carries no ``attr-`` property, the
    ``fk-<target attribute id>-<n>`` property names the attribute it points at."""
    _files_source(env, tmp_path)
    cls, prop = m.OClass, m.OProperty
    model = m.MergedOntology(name="x", base="http://x/")
    persons = "term-5e7e3465-a1c7-4e0e-8b70-36e67c380d8e"
    teams = "term-28d36b0d-eab1-455b-931b-9e7a77a4db71"
    model.classes = {
        persons: cls(persons, "Persons", "structured", term_id="p"),
        teams: cls(teams, "Teams", "structured", term_id="t"),
    }
    tid = "73232c35-ecf8-4224-84ed-87a47d80bb6f"
    model.properties = {
        f"attr-{tid}": prop(
            f"attr-{tid}", "datatype", "id", teams, "xsd:integer", "structured",
            source_column="public.teams.id", owner="hanbit",
        ),
        f"fk-{tid}-0": prop(
            f"fk-{tid}-0", "object", "team_id refers to Teams", persons, teams, "semantic_fk",
            source_column="public.people.team_id", owner="hanbit",
        ),
    }  # fmt: skip
    _save(env, model)
    col = _col(_get(env.admin).json(), "people", "team_id")
    assert col["references"] == {"table": "teams", "column": "id", "inferred": True}
    assert col["concepts"] == [{"id": persons, "label": "Persons", "kind": "term"}]


def test_publish_approval_serves_concepts_of_the_published_revision(env, tmp_path):
    _files_source(env, tmp_path)
    _save(env, _model(label="공개된 개념"))
    env.beta.set_publish_approval(True, by="admin@example.com")
    _save(env, _model(label="후보 개념"))  # a candidate, not published
    labels = [c["label"] for c in _col(_get(env.admin).json(), "people", "kind")["concepts"]]
    assert "공개된 개념" in labels and "후보 개념" not in labels


def test_database_source_is_lineage_only(env):
    src = env.beta.add_source(name="crm", kind="database", locator="postgres://u:p@h:5432/crm")
    lineage = {
        "tables": {
            "public.customers": {
                "origin": {"kind": "table"},
                "columns": {"id": {"type": "bigint"}, "name": {"type": "text"}},
            },
            "public.orders": {
                "origin": {"kind": "table"},
                "columns": {
                    "customer_id": {
                        "type": "bigint",
                        "references": {"table": "public.customers", "column": "id"},
                    }
                },
            },
            "public.big_orders": {
                "origin": {"kind": "view", "derived_from": ["public.orders"]},
                "columns": {"id": {"type": "bigint"}},
            },
        }
    }
    env.beta.set_source_profile(src.id, None, lineage)
    model = _model()
    model.properties["attr-db"] = m.OProperty(
        "attr-db",
        "datatype",
        "name",
        "term-t1",
        "LITERAL",
        "structured",
        source_column="public.customers.name",
        owner="crm",
    )
    _save(env, model)
    body = _get(env.admin, "crm").json()
    assert body["kind"] == "database" and "unavailable" not in body
    customers = next(t for t in body["tables"] if t["name"] == "public.customers")
    assert customers["rows"] is None and customers["origin"] == {"kind": "table"}
    assert customers["columns"][1] == {
        "name": "name",
        "type": "text",
        "concepts": [
            {"id": "term-t1", "label": "Persons", "kind": "term"},
            {"id": "concept-c1", "label": "계약", "kind": "entity"},
            {"id": "concept-c2", "label": "분류", "kind": "metric"},
        ],
    }
    view = next(t for t in body["tables"] if t["name"] == "public.big_orders")
    assert view["origin"] == {"kind": "view"} and view["derived_from"] == ["public.orders"]
    ref = _col(body, "public.orders", "customer_id")["references"]
    assert ref == {"table": "public.customers", "column": "id"}
    assert not any("masked" in c for t in body["tables"] for c in t["columns"])


def test_database_source_without_introspector(env):
    src = env.beta.add_source(name="my", kind="database", locator="mysql://u:p@h:3306/x")
    env.beta.set_source_profile(src.id, None, {"tables": {}, "unavailable": "no_introspector"})
    body = _get(env.admin, "my").json()
    assert body["tables"] == [] and body["unavailable"] == "no_introspector"


def test_not_built_and_documents(env):
    env.beta.add_source(name="never", kind="files", locator=json.dumps({"path": "/x"}))
    env.beta.add_source(name="docs", kind="documents", locator=json.dumps({"path": "/y"}))
    body = _get(env.admin, "never").json()
    assert body["tables"] == [] and body["unavailable"] == "not_built"
    docs = _get(env.admin, "docs").json()
    assert docs["kind"] == "documents" and docs["tables"] == []
    assert "unavailable" not in docs


def test_a_skipped_table_lists_its_columns_from_the_lineage(env, tmp_path):
    src, profile, lineage = _files_source(env, tmp_path)
    profile["tables"]["people"] = {"skipped": "timeout"}
    env.beta.set_source_profile(src.id, profile, lineage)
    people = next(t for t in _get(env.admin).json()["tables"] if t["name"] == "people")
    assert people["skipped"] == "timeout" and people["rows"] is None
    assert [c["name"] for c in people["columns"]] == ["id", "team_id", "kind", "이메일"]


def test_error_bodies_carry_no_secret(env, tmp_path):
    _files_source(env, tmp_path)
    for client, path in (
        (env.admin, f"{BETA}/sources/missing/profile"),
        (env.client("stranger@example.com"), f"{BETA}/sources/hanbit/profile"),
        (env.client(None), f"{BETA}/sources/hanbit/profile"),
    ):
        resp = client.get(path)
        assert resp.status_code in (401, 404)
        assert SECRET not in resp.text and SECRET_KIND not in resp.text
        assert str(tmp_path) not in resp.text


# --- CLI ---------------------------------------------------------------------------------------


def _cli_env(isolated_env, monkeypatch, tmp_path):
    monkeypatch.setenv("ONTOLOGY_DATA_GRADES", "1")
    from ontology.config import Settings
    from ontology.store.db import Store

    store = Store.for_home(Settings.from_env().home)
    (tmp_path / "p.csv").write_text(
        "id,kind\n" + "".join(f"{i},{'a' if i % 2 else 'b'}\n" for i in range(10))
    )
    src = store.add_source(name="cli", kind="files", locator=json.dumps({"path": str(tmp_path)}))
    duck = duckdb.connect()
    plans = loaders.read_tables([tmp_path / "p.csv"], duck, [])
    store.set_source_profile(src.id, *source_profiles.profile_tables(plans, duck))
    duck.close()
    return store


def test_cli_json_is_the_api_body_and_table_masks(isolated_env, monkeypatch, tmp_path):
    store = _cli_env(isolated_env, monkeypatch, tmp_path)
    res = runner.invoke(cli_app, ["source", "profile", "cli", "--json"])
    assert res.exit_code == 0, res.output
    body = json.loads(res.output)
    assert body["source"] == "cli" and body["tables"][0]["name"] == "p"
    assert body["tables"][0]["columns"][1]["masked"] == "unconfirmed"
    res = runner.invoke(cli_app, ["source", "profile", "cli"])
    assert res.exit_code == 0, res.output
    assert "p (10 rows)" in res.output and "masked" in res.output and "p.csv" in res.output
    assert "COLUMN" in res.output and "REFERENCES" in res.output
    store.confirm_source_grades({store.get_source("cli").id: "S"}, by="t")
    res = runner.invoke(cli_app, ["source", "profile", "cli"])
    assert "masked" not in res.output and "a (5)" in res.output


def test_cli_korean_masked_word(isolated_env, monkeypatch, tmp_path):
    _cli_env(isolated_env, monkeypatch, tmp_path)
    monkeypatch.setenv("ONTOLOGY_LANG", "ko")
    res = runner.invoke(cli_app, ["source", "profile", "cli"])
    assert res.exit_code == 0, res.output
    assert "가려짐" in res.output and "어디서 왔나" in res.output


def _db_source(env):
    src = env.beta.add_source(name="crm", kind="database", locator="postgres://u:p@h:5432/crm")
    env.beta.set_source_profile(
        src.id,
        None,
        {
            "tables": {
                "public.customers": {
                    "origin": {"kind": "table"},
                    "columns": {"id": {"type": "bigint"}, "name": {"type": "text"}},
                }
            }
        },
    )
    return src


def test_grade_findings_are_merged_into_database_columns(env):
    src = _db_source(env)
    env.beta.set_detected_grade(
        src.id,
        "C",
        {
            "columns": [
                {"table": "customers", "column": "name", "grade": "C", "rule": "name"},
                {"table": "gone", "column": "x", "grade": "R", "rule": "rrn"},
            ]
        },
    )
    body = _get(env.admin, "crm").json()
    name = _col(body, "public.customers", "name")
    assert (name["grade"], name["rule"]) == ("C", "name")
    assert "grade" not in _col(body, "public.customers", "id")
    # a flagged column the answer has no row for stays visible
    assert body["flagged_elsewhere"] == [
        {"table": "gone", "column": "x", "grade": "R", "rule": "rrn"}
    ]


def test_grade_findings_reach_files_columns_and_the_profile_rule_wins(env, tmp_path):
    src, *_ = _files_source(env, tmp_path)
    env.beta.set_detected_grade(
        src.id,
        "R",
        {
            "columns": [
                {"table": "people", "column": "이메일", "grade": "R", "rule": "financial"},
                {"table": "people", "column": "kind", "grade": "C", "rule": "name"},
            ]
        },
    )
    body = _get(env.admin).json()
    mail = _col(body, "people", "이메일")
    assert mail["masked"] == "rule" and mail["rule"] == "email" and mail["grade"] == "C"
    kind = _col(body, "people", "kind")
    assert (kind["grade"], kind["rule"]) == ("C", "name")
    assert "flagged_elsewhere" not in body


def test_a_profile_older_than_the_latest_load_is_stale(env, tmp_path):
    src, *_ = _files_source(env, tmp_path)
    assert "unavailable" not in _get(env.admin).json()  # no manifest yet: nothing to compare
    stamp = env.beta.set_file_manifest(src.id, {})
    stale = _get(env.admin).json()
    assert stale["tables"] == [] and stale["unavailable"] == "stale"
    env.beta.stamp_source_profile(src.id, stamp)
    assert _get(env.admin).json()["tables"]
    env.beta.set_file_manifest(src.id, {})  # a later load that stored no profile
    assert _get(env.admin).json()["unavailable"] == "stale"


def test_self_referencing_fk_column_gets_the_owning_term(env, tmp_path):
    """A key that points back at its own table has no ``fk-`` property in the real model (the
    engine links two Terms); the declared reference still ties the column to the table's Term,
    while a plain column no property names stays empty."""
    src, profile, lineage = _files_source(env, tmp_path)
    lineage["tables"]["people"]["columns"]["이메일"]["references"] = {
        "table": "people", "column": "id",
    }  # fmt: skip
    env.beta.set_source_profile(src.id, profile, lineage)
    _save(env, _model())
    body = _get(env.admin).json()
    col = _col(body, "people", "이메일")
    assert col["references"] == {"table": "people", "column": "id"}
    assert [c["label"] for c in col["concepts"]] == ["Persons", "계약", "분류"]
    assert _col(body, "people", "id")["concepts"] == []
