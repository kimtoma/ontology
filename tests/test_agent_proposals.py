# SPDX-License-Identifier: MIT
"""Agents may propose, people decide: ``propose_claim`` / ``report_conflict``, the
``agent_proposals`` table, the review inbox's ``agent`` category and what a decision does
(an alias or definition decision the next apply reflects; a conflict only recorded)."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from ontology.ontology import proposals as props
from ontology.store.agent_proposals import Proposal, fingerprint
from ontology.store.db import Store
from ontology.store.documents import DocumentStore
from tests.test_agent_api import MCP, REST, _auth, _rpc, _tool
from tests.test_build import env  # noqa: F401 - the build fixture
from tests.test_decisions import ops  # noqa: F401
from tests.test_ops_api import API, _items, api  # noqa: F401 - the pipeline fixture
from tests.test_verify import svc  # noqa: F401 - a small seeded snapshot with a token

QUOTE = "계약은 고객과 맺는 약정"
SHA = "ab" * 32


def _err(res):
    assert res["isError"] is True, res
    return json.loads(res["content"][0]["text"])


def _token(c, scopes=("propose",), name="proposer"):
    made = c.post("/api/agent/tokens", json={"name": name, "scopes": list(scopes)}).json()
    return made["token"], made["record"]["id"]


def _ok(res):
    assert res["isError"] is False, res
    return res["structuredContent"]


def _synonym(c, token, value="약정", evidence=None, **kw):
    return _tool(
        c,
        token,
        "propose_claim",
        {
            "kind": "synonym",
            "concept": "term-t-c",
            "value": value,
            "evidence": evidence or [{"sha256": SHA, "quote": QUOTE}],
            **kw,
        },
    )


# --- the tools ---------------------------------------------------------------------------


def test_tools_are_listed_after_submit_action_and_are_write_tools(svc):  # noqa: F811
    from ontology.web import agent_api

    c, token, _ = svc
    names = [t["name"] for t in _rpc(c, token, "tools/list")["result"]["tools"]]
    at = names.index("submit_action")
    assert names[at + 1 : at + 3] == ["propose_claim", "report_conflict"]
    assert {"propose_claim", "report_conflict"} <= agent_api.WRITE_TOOLS
    tools = c.get("/api/agent/tools").json()
    assert {"propose_claim", "report_conflict"} <= set(tools["write_tools"])


def test_read_tokens_are_refused_like_submit_action(svc):  # noqa: F811
    c, token, _ = svc  # a read token
    err = _err(_synonym(c, token))
    assert err["error"] == "scope_required" and "propose or execute" in err["detail"]
    conflict = _tool(
        c,
        token,
        "report_conflict",
        {"concept": "term-t-c", "statement": "x", "evidence": [{"sha256": SHA, "quote": QUOTE}]},
    )
    assert _err(conflict)["error"] == "scope_required"
    rest = c.post(f"{REST}/proposals/claim", json={}, headers=_auth(token))
    assert rest.status_code == 403 or rest.status_code == 400


def test_propose_synonym_stores_a_pending_row_audits_and_dedupes(svc):  # noqa: F811
    c, _, _ = svc
    token, tid = _token(c)
    first = _ok(_synonym(c, token, value="  계약은   고객과 ", note="seen in the rules"))
    p = first["proposal"]
    assert first["duplicate"] is False and p["status"] == "pending" and p["kind"] == "synonym"
    assert p["value"] == "계약은 고객과" and p["concept"] == "term-t-c" and p["revision"] == 1
    assert p["evidence"] == [{"sha256": SHA, "quote": QUOTE, "document": "계약관리규정"}]
    assert first["basis"]["revision"] == 1
    again = _ok(_synonym(c, token, value="계약은 고객과"))  # same suggestion, other spacing
    assert again["duplicate"] is True and again["proposal"]["id"] == p["id"]
    other, _ = _token(c, name="second")
    assert (
        _ok(_synonym(c, other, value="계약은 고객과"))["proposal"]["id"] == p["id"]
    )  # dedupe is per project
    db = sqlite3.connect(Path(c.app.state.api.settings.home) / "ontology.db")
    rows = db.execute(
        "SELECT kind, concept_id, token_id, status, revision, fingerprint, requested_for "
        "FROM agent_proposals"
    ).fetchall()
    assert rows == [
        (
            "synonym",
            "term-t-c",
            tid,
            "pending",
            1,
            fingerprint("synonym", "term-t-c", {"value": "계약은 고객과"}),
            "",
        )
    ]
    audit = db.execute(
        "SELECT action, target, detail_json FROM audit_log WHERE action = 'proposal.create'"
    ).fetchall()
    assert len(audit) == 1 and audit[0][1] == p["id"]
    detail = json.loads(audit[0][2])
    assert detail["kind"] == "synonym" and detail["token_id"] == tid and detail["via"] == "agent"
    assert token not in json.dumps(audit)
    # REST mirrors the tool
    resp = c.post(
        f"{REST}/proposals/claim",
        json={
            "kind": "definition",
            "concept": "계약",
            "value": "고객과 맺는 약정으로 기간이 있다.",
            "evidence": [{"sha256": SHA, "quote": QUOTE}],
        },
        headers=_auth(token),
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["proposal"]["kind"] == "definition"
    spec = c.get(f"{REST}/openapi.json", headers=_auth(token)).json()
    assert (
        f"{REST}/proposals/claim" in spec["paths"] and f"{REST}/proposals/conflict" in spec["paths"]
    )


def test_execute_scope_may_propose_too(svc):  # noqa: F811
    c, _, _ = svc
    token, _ = _token(c, scopes=("execute",))
    assert _ok(_synonym(c, token))["proposal"]["status"] == "pending"


@pytest.mark.parametrize(
    "evidence",
    [
        None,
        [],
        "text",
        [{"sha256": "00" * 32, "quote": QUOTE}],  # no such document
        [{"sha256": SHA, "quote": "계약은 고객과 맺지 않는다"}],  # not in any chunk
        [{"sha256": SHA}],
        [{"quote": QUOTE}],
        [{"sha256": SHA, "quote": QUOTE, "extra": 1}],
        [{"sha256": SHA, "quote": ""}],
        [{"sha256": SHA, "quote": "계약" * 201}],  # over 400 characters
        [{"sha256": SHA, "quote": QUOTE}] * 5 + [{"sha256": SHA, "quote": QUOTE}],
        [{"sha256": 5, "quote": QUOTE}],
        ["계약은 고객과 맺는 약정"],
    ],
)
def test_evidence_must_be_a_verbatim_quote_of_a_stored_document(svc, evidence):  # noqa: F811
    c, _, _ = svc
    token, _ = _token(c)
    args = {"kind": "synonym", "concept": "term-t-c", "value": "약정"}
    if evidence is not None:
        args["evidence"] = evidence
    err = _err(_tool(c, token, "propose_claim", args))
    assert err["error"] == "unverifiable_evidence"
    rest = c.post(f"{REST}/proposals/claim", json=args, headers=_auth(token))
    assert rest.status_code == 400 and rest.json()["error"] == "unverifiable_evidence"
    db = sqlite3.connect(Path(c.app.state.api.settings.home) / "ontology.db")
    assert db.execute("SELECT count(*) FROM agent_proposals").fetchone() == (0,)


def test_whitespace_is_normalised_but_the_quote_stays_verbatim(svc):  # noqa: F811
    c, _, _ = svc
    token, _ = _token(c)
    spaced = [{"sha256": SHA, "quote": "계약은  고객과\n맺는   약정"}]
    out = _ok(_synonym(c, token, evidence=spaced))
    assert out["proposal"]["evidence"][0]["quote"] == QUOTE


@pytest.mark.parametrize(
    ("kind", "concept", "value", "code"),
    [
        ("synonym", "term-t-c", "x" * 81, "invalid_value"),
        ("synonym", "term-t-c", "   ", "invalid_value"),
        ("synonym", "term-t-c", "Agree​ment", "invalid_value"),  # invisible character
        ("synonym", "term-t-c", "Contracts", "already_present"),
        ("synonym", "term-t-c", "계약서", "already_present"),
        ("synonym", "계약", "Agreement", "unsupported_target"),  # a document concept
        ("definition", "term-t-c", "A definition long enough.", "unsupported_target"),
        ("definition", "계약", "짧다", "invalid_value"),
        ("definition", "계약", "정" * 601, "invalid_value"),
        ("synonym", "no-such-concept", "Agreement", "unknown_concept"),
    ],
)
def test_values_and_targets_are_checked(svc, kind, concept, value, code):  # noqa: F811
    c, _, _ = svc
    token, _ = _token(c)
    res = _tool(
        c,
        token,
        "propose_claim",
        {
            "kind": kind,
            "concept": concept,
            "value": value,
            "evidence": [{"sha256": SHA, "quote": QUOTE}],
        },
    )
    assert _err(res)["error"] == code


def test_invalid_arguments_are_schema_errors(svc):  # noqa: F811
    c, _, _ = svc
    token, _ = _token(c)
    for args in (
        {},
        {"kind": "conflict", "concept": "x", "value": "y"},  # conflicts have their own tool
        {"kind": "synonym", "concept": "x", "value": "y", "other": 1},
    ):
        assert _err(_tool(c, token, "propose_claim", args))["error"] == "invalid_arguments"


def test_report_conflict_takes_a_statement_of_500_characters(svc):  # noqa: F811
    c, _, _ = svc
    token, _ = _token(c)
    good = {"sha256": SHA, "quote": QUOTE}
    out = _ok(
        _tool(
            c,
            token,
            "report_conflict",
            {
                "concept": "Contracts",
                "statement": "A contract is not an agreement.",
                "evidence": [good],
            },
        )
    )
    assert out["proposal"]["kind"] == "conflict" and out["proposal"]["concept"] == "term-t-c"
    long = _tool(
        c,
        token,
        "report_conflict",
        {"concept": "term-t-c", "statement": "x" * 501, "evidence": [good]},
    )
    assert _err(long)["error"] == "invalid_value"
    none = _tool(c, token, "report_conflict", {"concept": "term-t-c", "statement": "x"})
    assert _err(none)["error"] == "unverifiable_evidence"
    rest = c.post(
        f"{REST}/proposals/conflict",
        json={"concept": "계약", "statement": "Different term.", "evidence": [good]},
        headers=_auth(token),
    )
    assert rest.status_code == 200 and rest.json()["proposal"]["concept"].startswith("concept-")


def test_a_token_holds_at_most_fifty_pending_proposals(svc, monkeypatch):  # noqa: F811
    c, _, _ = svc
    assert props.PENDING_PER_TOKEN == 50
    monkeypatch.setattr(props, "PENDING_PER_TOKEN", 2)
    token, _ = _token(c)
    for n in range(2):
        _ok(_synonym(c, token, value=["계약은", "고객과"][n]))
    res = _synonym(c, token, value="맺는")
    assert _err(res)["error"] == "proposal_quota"
    rest = c.post(
        f"{REST}/proposals/claim",
        json={
            "kind": "synonym",
            "concept": "term-t-c",
            "value": "약정",
            "evidence": [{"sha256": SHA, "quote": QUOTE}],
        },
        headers=_auth(token),
    )
    assert rest.status_code == 429 and rest.json()["error"] == "proposal_quota"
    # a duplicate is not a new proposal: it still answers
    assert _ok(_synonym(c, token, value="고객과"))["duplicate"] is True
    other, _ = _token(c, name="other")
    assert _ok(_synonym(c, other, value="고객"))["duplicate"] is False


def test_a_proposal_is_not_evidence_and_only_counts_show(svc):  # noqa: F811
    c, token, _ = svc
    writer, _ = _token(c)
    before = _ok(_tool(c, token, "get_concept", {"id": "term-t-c"}))
    assert before["pending_proposals"] == 0 and before["open_conflicts"] == 0
    _ok(_synonym(c, writer, value="약정", note="Zebra-note"))
    _ok(
        _tool(
            c,
            writer,
            "report_conflict",
            {
                "concept": "term-t-c",
                "statement": "Zebra-statement",
                "evidence": [{"sha256": SHA, "quote": QUOTE}],
            },
        )
    )
    after = _ok(_tool(c, token, "get_concept", {"id": "term-t-c"}))
    assert after["pending_proposals"] == 2 and after["open_conflicts"] == 0
    assert "Zebra" not in json.dumps(after)  # no proposal text anywhere in the answer
    for key in ("evidence", "synonyms", "definition"):
        assert after.get(key) == before.get(key)
    found = _ok(_tool(c, token, "search_concepts", {"query": "Zebra"}))
    assert found["items"] == []
    ui = c.get("/api/ontology/concepts/term-t-c").json()
    assert ui["pending_proposals"] == 2 and "Zebra" not in json.dumps(ui)


# --- review: decide, apply, undo ---------------------------------------------------------


def _doc_quote(ctx):
    docs = DocumentStore(ctx["store"])
    for source in ctx["store"].list_sources():
        if source.kind != "documents":
            continue
        for d in docs.list_documents(source.id):
            for chunk in docs.chunks_for_document(d.id):
                if "수납" in chunk.text:
                    return d.sha256, "청구서를 발행하고 수납을 확인한다"
    raise AssertionError("no chunk about 수납")


def _agent_items(c, **params):
    return _items(c, category="agent", size=100, **params)


def test_review_lists_proposals_with_quotes_token_and_revision(api):  # noqa: F811
    c = api["api"]
    sha, quote = _doc_quote(api)
    token, tid = _token(c, name="triage-bot")
    res = _tool(
        c,
        token,
        "propose_claim",
        {
            "kind": "synonym",
            "concept": "Customer",
            "value": "수납",
            "evidence": [{"sha256": sha, "quote": quote}],
            "note": "billing talks about clients",
        },
    )
    pid = _ok(res)["proposal"]["id"]
    listing = _agent_items(c)
    assert listing["counts"]["agent"] == 1 and listing["counts"]["total"] >= 1
    (item,) = listing["items"]
    assert item["id"] == f"ag:{pid}" and item["category"] == "agent"
    assert item["proposal"]["kind"] == "synonym" and item["proposal"]["value"] == "수납"
    assert item["proposal"]["token"] == {"id": tid, "name": "triage-bot"}
    assert item["proposal"]["revision"] == 1 and item["proposal"]["stale"] is False
    assert item["concept"]["name"] == "Customer" and item["term"]["id"] == "t-customer"
    assert item["evidence"][0]["quote"] == quote and item["evidence"][0]["document"]
    assert item["rationale"] == "billing talks about clients" and item["decision"] is None
    assert all(i["category"] != "agent" for i in _items(c, size=100, category="proposals")["items"])
    assert c.get(f"{API}/review/pending-count").json()["counts"]["agent"] == 1


def test_accepting_a_synonym_is_an_alias_decision_the_next_apply_reflects(api):  # noqa: F811
    from ontology.store.decisions import DecisionStore

    c = api["api"]
    sha, quote = _doc_quote(api)
    token, _ = _token(c)
    pid = _ok(
        _tool(
            c,
            token,
            "propose_claim",
            {
                "kind": "synonym",
                "concept": "term-t-customer",
                "value": "수납",
                "evidence": [{"sha256": sha, "quote": quote}],
            },
        )
    )["proposal"]["id"]
    unapplied = c.get(f"{API}/review/pending-count").json()["unapplied"]
    url = f"{API}/review/ag:{pid}/decision"
    # nothing changed by proposing
    detail = c.get(f"{API}/ontology/concepts/term-t-customer").json()
    assert "수납" not in detail["synonyms"]
    resp = c.post(url, json={"decision": "accept", "note": "ok"})
    assert resp.status_code == 200, resp.text
    assert resp.json()["item"]["decision"]["decision"] == "accept"
    stored = DecisionStore(api["store"]).get("alias", "t-customer|수납")
    assert stored.decision == "accept" and stored.payload["agent_proposal"] == pid
    assert stored.applied_revision is None and stored.note == "ok"
    assert c.get(f"{API}/review/pending-count").json()["unapplied"] == unapplied + 1
    assert _agent_items(c)["counts"]["agent"] == 0
    assert [i["id"] for i in _agent_items(c, status="decided")["items"]] == [f"ag:{pid}"]
    assert c.post(url, json={"decision": "accept"}).status_code == 409  # already decided
    run = c.post(f"{API}/runs", json={"kind": "apply"}).json()["run_id"]
    api["runs"].join(run, 10)
    assert c.get(f"{API}/runs/{run}").json()["status"] == "succeeded"
    after = c.get(f"{API}/ontology/concepts/term-t-customer").json()
    assert "수납" in after["synonyms"]
    # undo: the proposal is pending again and the alias decision is gone
    assert c.delete(url).status_code == 200
    assert DecisionStore(api["store"]).get("alias", "t-customer|수납") is None
    assert [i["id"] for i in _agent_items(c)["items"]] == [f"ag:{pid}"]
    assert c.delete(url).status_code == 404


def test_accepting_a_definition_uses_the_definition_decision(api):  # noqa: F811
    from ontology.store.decisions import DecisionStore

    c = api["api"]
    sha, quote = _doc_quote(api)
    token, _ = _token(c)
    text = "청구서를 발행한 뒤 고객의 납부를 확인하는 일."
    pid = _ok(
        _tool(
            c,
            token,
            "propose_claim",
            {
                "kind": "definition",
                "concept": "수납",
                "value": text,
                "evidence": [{"sha256": sha, "quote": quote}],
            },
        )
    )["proposal"]["id"]
    item = _agent_items(c)["items"][0]
    cid = item["concept"]["id"]
    url = f"{API}/review/ag:{pid}/decision"
    short = c.post(url, json={"decision": "accept", "text": "짧다"})
    assert short.status_code == 400 and short.json()["error"] == "invalid_definition"
    assert c.post(url, json={"decision": "reject", "text": text}).status_code == 400
    assert c.post(url, json={"decision": "acknowledge"}).status_code == 400
    assert c.post(url, json={"decision": "accept"}).status_code == 200
    d = DecisionStore(api["store"]).get("definition", cid)
    assert d.payload["text"] == text and d.payload["agent_proposal"] == pid
    run = c.post(f"{API}/runs", json={"kind": "apply"}).json()["run_id"]
    api["runs"].join(run, 10)
    assert text in str(c.get(f"{API}/ontology/concepts/{item['concept']['node']}").json())
    assert c.delete(url).status_code == 200
    assert DecisionStore(api["store"]).get("definition", cid) is None


def test_a_definition_can_be_edited_when_accepted(api):  # noqa: F811
    from ontology.store.decisions import DecisionStore

    c = api["api"]
    sha, quote = _doc_quote(api)
    token, _ = _token(c)
    pid = _ok(
        _tool(
            c,
            token,
            "propose_claim",
            {
                "kind": "definition",
                "concept": "수납",
                "value": "원래 제안한 정의입니다 길게.",
                "evidence": [{"sha256": sha, "quote": quote}],
            },
        )
    )["proposal"]["id"]
    edited = "사람이 고친 정의입니다 충분히 길게."
    assert (
        c.post(
            f"{API}/review/ag:{pid}/decision", json={"decision": "accept", "text": edited}
        ).status_code
        == 200
    )
    cid = _agent_items(c, status="decided")["items"][0]["concept"]["id"]
    assert DecisionStore(api["store"]).get("definition", cid).payload["text"] == edited


def test_a_conflict_is_only_recorded_and_counted_on_the_concept(api):  # noqa: F811
    c = api["api"]
    sha, quote = _doc_quote(api)
    token, _ = _token(c)
    pid = _ok(
        _tool(
            c,
            token,
            "report_conflict",
            {
                "concept": "Customer",
                "statement": "Docs call customers clients.",
                "evidence": [{"sha256": sha, "quote": quote}],
            },
        )
    )["proposal"]["id"]
    unapplied = c.get(f"{API}/review/pending-count").json()["unapplied"]
    before = c.get(f"{API}/ontology/concepts/term-t-customer").json()
    assert before["pending_proposals"] == 1 and before["open_conflicts"] == 0
    url = f"{API}/review/ag:{pid}/decision"
    assert c.post(url, json={"decision": "accept", "note": "real"}).status_code == 200
    after = c.get(f"{API}/ontology/concepts/term-t-customer").json()
    assert after["pending_proposals"] == 0 and after["open_conflicts"] == 1
    for key in ("synonyms", "definition", "evidence", "status"):
        assert after[key] == before[key]
    assert c.get(f"{API}/review/pending-count").json()["unapplied"] == unapplied  # no apply work
    assert c.delete(url).status_code == 200
    reopened = c.get(f"{API}/ontology/concepts/term-t-customer").json()
    assert reopened["pending_proposals"] == 1 and reopened["open_conflicts"] == 0


def test_rejecting_records_the_note_and_leaves_the_ontology_alone(api):  # noqa: F811
    from ontology.store.decisions import DecisionStore

    c = api["api"]
    sha, quote = _doc_quote(api)
    token, _ = _token(c)
    pid = _ok(
        _tool(
            c,
            token,
            "propose_claim",
            {
                "kind": "synonym",
                "concept": "Customer",
                "value": "청구서",
                "evidence": [{"sha256": sha, "quote": quote}],
            },
        )
    )["proposal"]["id"]
    resp = c.post(f"{API}/review/ag:{pid}/decision", json={"decision": "reject", "note": "no"})
    assert resp.status_code == 200
    assert (
        resp.json()["decision"]["decision"] == "reject" and resp.json()["decision"]["note"] == "no"
    )
    assert DecisionStore(api["store"]).list() == [] or all(
        d.kind != "alias" for d in DecisionStore(api["store"]).list()
    )
    row = Store.for_home(api["settings"].home).project().agent_proposals().get(pid)
    assert row.status == "rejected" and row.note == "no" and row.decided_by
    # a rejected suggestion does not come back
    again = _tool(
        c,
        token,
        "propose_claim",
        {
            "kind": "synonym",
            "concept": "Customer",
            "value": "청구서",
            "evidence": [{"sha256": sha, "quote": quote}],
        },
    )
    assert _err(again)["error"] == "already_rejected"
    assert len(Store.for_home(api["settings"].home).project().agent_proposals().list()) == 1
    audit = [a for a in _audit(c) if a["action"] == "review.decide"]
    assert audit and audit[0]["target"] == f"ag:{pid}"


def _audit(c):
    resp = c.get(f"{API}/audit")
    return resp.json().get("entries", []) if resp.status_code == 200 else []


def test_a_proposal_whose_concept_is_gone_cannot_be_accepted(api):  # noqa: F811
    c = api["api"]
    sha, quote = _doc_quote(api)
    token, _ = _token(c)
    pid = _ok(
        _tool(
            c,
            token,
            "propose_claim",
            {
                "kind": "synonym",
                "concept": "Customer",
                "value": "청구서",
                "evidence": [{"sha256": sha, "quote": quote}],
            },
        )
    )["proposal"]["id"]
    db = sqlite3.connect(Path(api["settings"].home) / "ontology.db")
    with db:
        db.execute(
            "UPDATE agent_proposals SET payload_json = json_set(payload_json, '$.term_id', 'gone')"
        )
    item = _agent_items(c)["items"][0]
    assert item["proposal"]["stale"] is True
    resp = c.post(f"{API}/review/ag:{pid}/decision", json={"decision": "accept"})
    assert resp.status_code == 409 and resp.json()["error"] == "concept_gone"
    assert c.post(f"{API}/review/ag:{pid}/decision", json={"decision": "reject"}).status_code == 200


def test_unknown_agent_items_are_404(api):  # noqa: F811
    c = api["api"]
    assert c.post(f"{API}/review/ag:nope/decision", json={"decision": "accept"}).status_code == 404
    assert c.get(f"{API}/review", params={"category": "agent"}).status_code == 200


def test_migration_v17_keeps_rows_and_is_idempotent(tmp_path, monkeypatch):
    from ontology.store import db

    assert db.MIGRATIONS[-1][0] >= 17
    store = Store(tmp_path / "ontology.db")
    store.migrate()
    with sqlite3.connect(store.path) as conn:
        conn.execute("DROP TABLE agent_proposals")
        conn.execute("DELETE FROM schema_version WHERE version >= 17")
    assert store.migrate() == db.MIGRATIONS[-1][0] == store.migrate()
    with sqlite3.connect(store.path) as conn:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(agent_proposals)")}
    assert {
        "id",
        "project_id",
        "kind",
        "concept_id",
        "payload_json",
        "evidence_json",
        "token_id",
        "requested_for",
        "status",
        "decided_by",
        "decided_at",
        "note",
        "created_at",
        "revision",
        "fingerprint",
    } <= cols


def test_fingerprint_is_canonical_and_case_insensitive():
    a = fingerprint("synonym", "term-x", {"value": "Foo  Bar"})
    assert a == fingerprint("synonym", "term-x", {"value": "foo bar"})
    assert a != fingerprint("definition", "term-x", {"value": "foo bar"})
    assert a != fingerprint("synonym", "term-y", {"value": "foo bar"})
    assert len(a) == 64


def test_the_unique_pending_index_holds_per_project(isolated_env):
    from ontology.config import Settings

    store = Store.for_home(Settings.from_env().home)
    p = store.project().agent_proposals()
    row = Proposal(kind="synonym", concept_id="c", token_id="t", fingerprint="f" * 64)
    first, outcome = p.add(row)
    assert outcome == "created"
    second, outcome = p.add(row)
    assert outcome == "duplicate" and second.id == first.id
    assert p.decide(first.id, "rejected", decided_by="x")
    assert p.add(row)[1] == "rejected"  # a rejected suggestion is not stored again
    assert MCP and REST  # the fixtures' constants stay imported for the module


def test_a_quote_under_twelve_characters_is_refused(svc):  # noqa: F811
    c, _, _ = svc
    token, _ = _token(c)
    res = _synonym(c, token, value="약정", evidence=[{"sha256": SHA, "quote": "고객과 맺는"}])
    assert _err(res)["error"] == "quote_too_short"
    res = _synonym(c, token, value="약정", evidence=[{"sha256": SHA, "quote": " 계약은   고객 "}])
    assert _err(res)["error"] == "quote_too_short"  # measured after whitespace normalisation


def test_a_synonym_must_appear_in_a_cited_quote(svc):  # noqa: F811
    c, _, _ = svc
    token, _ = _token(c)
    res = _synonym(c, token, value="Agreement")
    assert _err(res)["error"] == "value_not_in_evidence"
    rest = c.post(
        f"{REST}/proposals/claim",
        json={
            "kind": "synonym",
            "concept": "term-t-c",
            "value": "Agreement",
            "evidence": [{"sha256": SHA, "quote": QUOTE}],
        },
        headers=_auth(token),
    )
    assert rest.status_code == 400 and rest.json()["error"] == "value_not_in_evidence"
    assert _ok(_synonym(c, token, value="약정"))["duplicate"] is False  # in the quote
    # a definition is not held to it (its text is the claim, the quote its source)
    defn = _tool(
        c,
        token,
        "propose_claim",
        {
            "kind": "definition",
            "concept": "계약",
            "value": "A definition with other words in it.",
            "evidence": [{"sha256": SHA, "quote": QUOTE}],
        },
    )
    assert _ok(defn)["proposal"]["kind"] == "definition"


def test_a_rejected_suggestion_is_refused_with_409(svc):  # noqa: F811
    c, _, _ = svc
    token, _ = _token(c)
    pid = _ok(_synonym(c, token, value="약정"))["proposal"]["id"]
    store = Store.for_home(c.app.state.api.settings.home)
    assert store.project().agent_proposals().decide(pid, "rejected", decided_by="x")
    assert _err(_synonym(c, token, value="약정"))["error"] == "already_rejected"
    rest = c.post(
        f"{REST}/proposals/claim",
        json={
            "kind": "synonym",
            "concept": "term-t-c",
            "value": "약정",
            "evidence": [{"sha256": SHA, "quote": QUOTE}],
        },
        headers=_auth(token),
    )
    assert rest.status_code == 409 and rest.json()["error"] == "already_rejected"


def test_the_quota_holds_under_concurrent_adds(isolated_env):
    import threading

    from ontology.config import Settings

    p = Store.for_home(Settings.from_env().home).project().agent_proposals()
    outcomes: list[str] = []

    def add(n: int) -> None:
        row = Proposal(kind="synonym", concept_id="c", token_id="t", fingerprint=f"{n:064x}")
        outcomes.append(p.add(row, quota=3)[1])

    threads = [threading.Thread(target=add, args=(n,)) for n in range(12)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert outcomes.count("created") == 3 and p.count_pending("t") == 3


def test_undoing_an_accepted_proposal_restores_the_decision_it_overwrote(api):  # noqa: F811
    from ontology.store.decisions import Decision, DecisionStore

    c = api["api"]
    sha, quote = _doc_quote(api)
    token, _ = _token(c)
    text = "청구서를 발행한 뒤 고객의 납부를 확인하는 일."
    pid = _ok(
        _tool(
            c,
            token,
            "propose_claim",
            {
                "kind": "definition",
                "concept": "수납",
                "value": text,
                "evidence": [{"sha256": sha, "quote": quote}],
            },
        )
    )["proposal"]["id"]
    item = _agent_items(c)["items"][0]
    cid = item["concept"]["id"]
    decisions = DecisionStore(api["store"])
    human = "사람이 직접 쓴 수납의 정의, 열두 자 이상."
    decisions.put(
        Decision("definition", cid, "accept", {"text": human}, note="mine", decided_by="me")
    )
    url = f"{API}/review/ag:{pid}/decision"
    assert c.post(url, json={"decision": "accept"}).status_code == 200
    assert decisions.get("definition", cid).payload["text"] == text
    assert c.delete(url).status_code == 200
    back = decisions.get("definition", cid)
    assert back is not None and back.payload["text"] == human
    assert back.note == "mine" and back.decided_by == "me" and "replaced" not in back.payload
    assert "agent_proposal" not in back.payload
