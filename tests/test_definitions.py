# SPDX-License-Identifier: MIT
"""Writing a concept's definition from the review inbox: the ``definitions`` category, the
model's draft, the decision, and the snapshot after an apply."""

from __future__ import annotations

import pytest

from ontology.ontology.model import MergedOntology, OClass, OProperty
from ontology.store.decisions import Decision, DecisionStore
from tests.test_build import env  # noqa: F401 - the build fixture
from tests.test_decisions import ops  # noqa: F401
from tests.test_ops_api import API, _items, api  # noqa: F401

TEXT = "고객이 낸 요금을 받아 기록하는 일."


class FakeLLM:
    provider, model = "fake", "fake-1"

    def __init__(self, answer):
        self.answer, self.seen = answer, []

    async def structured(self, messages, schema, name):
        self.seen.append((messages, name))
        return self.answer


@pytest.fixture
def llm(monkeypatch):
    fake = FakeLLM({"definition": f"  {TEXT}  ", "grounded": True})
    monkeypatch.setattr("ontology.playground.llm.llm_for", lambda settings, **_: fake)
    return fake


def _thin(c):
    """Empty the stored definition of one document concept, so it needs writing."""
    listing = _items(c, category="definitions", size=100)
    assert listing["counts"]["definitions"] == listing["total"]
    return listing


def test_definitions_are_listed_on_request_only(api):  # noqa: F811
    c = api["api"]
    assert all(i["category"] != "definitions" for i in _items(c, size=100)["items"])
    listing = _thin(c)
    assert listing["total"] >= 1, "the fixture has no concept without a definition"
    item = listing["items"][0]
    assert item["id"].startswith("df:") and item["suggested_action"] == "accept"
    # work to pick up, not counted in the badge
    quality = c.get(f"{API}/ontology/quality").json()["checks"][1]
    assert quality["id"] == "defined" and quality["missing"] >= listing["total"]
    assert _items(c)["counts"]["total"] == sum(
        v for k, v in _items(c)["counts"].items() if k not in ("total", "definitions", "folds")
    )


def test_draft_accept_apply_and_undo(api, llm):  # noqa: F811
    c = api["api"]
    item = _thin(c)["items"][0]
    name = item["concept"]["name"]
    url = f"{API}/review/{item['id']}"
    drafted = c.post(f"{url}/draft")
    assert drafted.status_code == 200, drafted.text
    assert drafted.json() == {
        "item": item["id"],
        "text": TEXT,
        "grounded": True,
        "provider": "fake",
        "model": "fake-1",
    }
    facts = llm.seen[0][0][1]["content"]
    assert f"Name: {name}" in facts and "Kind:" in facts
    # nothing saved by a draft
    assert _thin(c)["items"][0]["decision"] is None
    assert c.post(f"{url}/decision", json={"decision": "accept"}).status_code == 400
    short = c.post(f"{url}/decision", json={"decision": "accept", "text": "짧다"})
    assert short.status_code == 400 and short.json()["error"] == "invalid_definition"
    assert (
        c.post(f"{url}/decision", json={"decision": "acknowledge", "text": TEXT}).status_code == 400
    )
    saved = c.post(f"{url}/decision", json={"decision": "accept", "text": TEXT, "drafted": True})
    assert saved.status_code == 200, saved.text
    payload = saved.json()["decision"]["payload"]
    assert (payload["text"], payload["drafted"], payload["concept_name"]) == (TEXT, True, name)
    assert c.get(f"{API}/review/pending-count").json()["unapplied"] >= 1
    assert item["id"] not in [i["id"] for i in _thin(c)["items"]]
    before = c.get(f"{API}/ontology/quality").json()["checks"][1]["passed"]
    run = c.post(f"{API}/runs", json={"kind": "apply"}).json()["run_id"]
    api["runs"].join(run, 10)
    assert c.get(f"{API}/runs/{run}").json()["status"] == "succeeded"
    node = item["concept"]["node"]
    detail = c.get(f"{API}/ontology/concepts/{node}").json()
    assert TEXT in str(detail)
    assert c.get(f"{API}/ontology/quality").json()["checks"][1]["passed"] == before + 1
    decided = _items(c, category="definitions", status="decided")["items"]
    assert [i["id"] for i in decided] == [item["id"]]
    # undone: the next apply takes the text off again
    assert c.delete(f"{url}/decision").status_code == 200
    assert c.get(f"{API}/review/pending-count").json()["unapplied"] >= 1


def test_draft_is_for_definitions_and_reports_provider_errors(api, monkeypatch):  # noqa: F811
    from ontology.playground.llm import LLMError

    c = api["api"]
    other = _items(c, size=100)["items"][0]["id"]
    assert c.post(f"{API}/review/{other}/draft").json()["error"] == "not_draftable"
    assert c.post(f"{API}/review/df:nope/draft").status_code == 404

    class Down(FakeLLM):
        async def structured(self, messages, schema, name):
            raise LLMError(504, "provider_timeout", "no answer")

    monkeypatch.setattr("ontology.playground.llm.llm_for", lambda settings, **_: Down({}))
    item = _thin(c)["items"][0]["id"]
    resp = c.post(f"{API}/review/{item}/draft")
    assert resp.status_code == 504 and resp.json()["error"] == "provider_timeout"
    empty = FakeLLM({"definition": " ", "grounded": False})
    monkeypatch.setattr("ontology.playground.llm.llm_for", lambda settings, **_: empty)
    assert c.post(f"{API}/review/{item}/draft").json()["error"] == "empty_draft"


def test_a_definition_decision_leads_the_class_definitions():
    from ontology.ontology.model import _add_decisions

    m = MergedOntology(name="t", base="http://x/")
    m.classes["concept-c1"] = OClass(
        "concept-c1", "수납", "document", definitions=["Glossary term 수납."]
    )
    m.properties["p"] = OProperty("p", "object", "r", "concept-c1", "concept-c1", "document")

    class Docs:
        source = "docs"
        concepts = [type("C", (), {"id": "c1", "name": "수납"})()]

    d = Decision("definition", "c1", "accept", {"text": TEXT})
    gone = Decision("definition", "c9", "accept", {"text": TEXT})
    _add_decisions(m, [Docs()], {}, [d, gone])
    assert m.classes["concept-c1"].definitions == [TEXT, "Glossary term 수납."]
    assert [x["subject"] for x in m.decisions] == ["c1"]


def test_the_store_refuses_a_definition_without_text(isolated_env):
    from ontology.config import Settings
    from ontology.store.db import Store

    decisions = DecisionStore(Store.for_home(Settings.from_env().home))
    with pytest.raises(ValueError):
        decisions.put(Decision("definition", "c1", "accept", {"text": "x"}))
    with pytest.raises(ValueError):
        decisions.put(Decision("definition", "c1", "reject", {"text": TEXT}))
    assert (
        decisions.put(Decision("definition", "c1", "accept", {"text": TEXT})).kind == "definition"
    )
    assert [d.kind for d in decisions.list()] == ["definition"]


@pytest.mark.parametrize("grade", ["C", "S"])
def test_draft_declares_the_project_grade(api, monkeypatch, grade):  # noqa: F811
    import dataclasses

    seen: list = []

    def fake_llm_for(settings, **kw):
        seen.append(kw.get("grade"))
        return FakeLLM({"definition": TEXT, "grounded": True})

    monkeypatch.setattr("ontology.playground.llm.llm_for", fake_llm_for)
    c = api["api"]
    a = c.app.state.api
    a.settings = dataclasses.replace(
        a.settings,
        external_max_grade="S",
        internal_chat_model="m",
        data_grades=True,
        internal_base_url="https://internal.example.test/v1",
    )
    view = a.store.project()
    a.store.confirm_source_grades({s.id: grade for s in view.list_sources()}, by="t")
    item = _thin(c)["items"][0]
    assert c.post(f"{API}/review/{item['id']}/draft").status_code == 200
    assert seen == [grade]
