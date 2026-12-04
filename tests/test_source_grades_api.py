# SPDX-License-Identifier: MIT
"""Data grades in the API: ``grade`` on source dicts, ``PUT /sources/grades``, its audit rows
and the off-means-unchanged rule."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from ontology.config import Settings
from ontology.store.accounts import Accounts
from ontology.store.db import Store
from ontology.web import app as web
from ontology.web.runs import RunManager

API = "/api"


def _client(monkeypatch, on: bool):
    monkeypatch.setenv("ONTOLOGY_DATA_GRADES", "1" if on else "0")
    settings = Settings.from_env()
    store = Store.for_home(settings.home)
    app = web.create_app(settings, runs=RunManager(settings, jobs=dict))
    ids = {
        n: store.add_source(name=n, kind="files", locator='{"path": "/nonexistent"}').id
        for n in ("a", "b")
    }
    return TestClient(app), store, ids


@pytest.fixture
def on(isolated_env, monkeypatch):
    return _client(monkeypatch, True)


@pytest.fixture
def off(isolated_env, monkeypatch):
    return _client(monkeypatch, False)


def _grades(store):
    return {sid: row["confirmed"] for sid, row in store.list_source_grades().items()}


def _audit(store, action="source.grade"):
    rows = Accounts(store).list_audit(action=action, limit=50)
    return list(reversed(rows))


def test_off_has_no_grade_key_and_the_route_is_404(off):
    c, store, ids = off
    items = c.get(f"{API}/sources").json()["sources"]
    assert items and all("grade" not in s for s in items)
    resp = c.put(f"{API}/sources/grades", json={"grades": {"a": "C"}})
    assert resp.status_code == 404 and resp.json()["error"] == "data_grades_off"
    assert _grades(store) == {}


def test_on_without_a_row_is_restricted_and_empty(on):
    c, _, _ = on
    for s in c.get(f"{API}/sources").json()["sources"]:
        assert s["grade"] == {
            "effective": "R",
            "detected": None,
            "detected_at": None,
            "confirmed": None,
            "confirmed_by": None,
            "confirmed_at": None,
            "findings": {},
        }


def test_detected_alone_does_not_lower_the_effective_grade(on):
    c, store, ids = on
    store.set_detected_grade(ids["a"], "C", {"pii": 2})
    grade = next(s for s in c.get(f"{API}/sources").json()["sources"] if s["name"] == "a")["grade"]
    assert grade["effective"] == "R" and grade["detected"] == "C"
    assert grade["findings"] == {"pii": 2} and grade["confirmed"] is None


def test_put_confirms_two_sources_and_audits_each(on):
    c, store, ids = on
    store.set_detected_grade(ids["a"], "C", {})
    resp = c.put(f"{API}/sources/grades", json={"grades": {"b": "S", "a": "O"}})
    assert resp.status_code == 200, resp.text
    got = resp.json()["sources"]
    assert [s["name"] for s in got] == ["b", "a"]  # request order
    assert [s["grade"]["effective"] for s in got] == ["S", "O"]
    assert all(s["grade"]["confirmed_by"] and s["grade"]["confirmed_at"] for s in got)
    assert _grades(store) == {ids["a"]: "O", ids["b"]: "S"}  # lower than detected is fine
    rows = _audit(store)
    assert [
        (r["target"], r["detail"]["from"], r["detail"]["to"], r["detail"]["detected"]) for r in rows
    ] == [
        ("b", None, "S", None),
        ("a", None, "O", "C"),
    ]
    # the same grade again is allowed and audited (from = the earlier confirmation)
    assert c.put(f"{API}/sources/grades", json={"grades": {"a": "O"}}).status_code == 200
    last = _audit(store)[-1]
    assert (last["detail"]["from"], last["detail"]["to"]) == ("O", "O")


def test_unknown_name_writes_nothing(on):
    c, store, _ = on
    resp = c.put(f"{API}/sources/grades", json={"grades": {"a": "S", "nope": "S"}})
    assert resp.status_code == 404 and resp.json()["error"] == "unknown_source"
    assert _grades(store) == {} and _audit(store) == []


@pytest.mark.parametrize(
    "body",
    [
        {"grades": {"a": "X"}},
        {"grades": {}},
        {"grades": {"a": "S"}, "extra": 1},
        {},
    ],
)
def test_invalid_bodies_write_nothing(on, body):
    c, store, _ = on
    resp = c.put(f"{API}/sources/grades", json=body)
    assert resp.status_code in (400, 422) and resp.json()["error"] == "invalid_request"
    assert _grades(store) == {} and _audit(store) == []


def test_too_many_entries_is_invalid(on):
    c, store, _ = on
    body = {"grades": {f"s{i}": "S" for i in range(501)}}
    assert c.put(f"{API}/sources/grades", json=body).status_code in (400, 422)
    assert _grades(store) == {}


def test_a_rebuild_keeps_the_confirmed_grade(on):
    c, store, ids = on
    c.put(f"{API}/sources/grades", json={"grades": {"a": "O"}})
    store.set_detected_grade(ids["a"], "R", {})
    grade = next(s for s in c.get(f"{API}/sources").json()["sources"] if s["name"] == "a")["grade"]
    assert grade["effective"] == "O" and grade["detected"] == "R"
