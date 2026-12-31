# SPDX-License-Identifier: MIT
"""The confirmation routes (``web/verified_api.py``) and the ``human_verified`` mark on the
concept list, the concept sheet, the graph, the trust summary and the review inbox."""

from tests.test_agent_api import REST, _auth, _tool
from tests.test_build import env  # noqa: F401 - the build fixture
from tests.test_decisions import OpsJudge, _no_models, _rows, ops  # noqa: F401
from tests.test_ops_api import API, _client
from tests.test_verify import CLAIM, svc  # noqa: F401

TERM = "term-t-customer"


def _concept(ops):  # noqa: F811
    return f"concept-{_rows(ops)['수납'].concept_id}"


def test_confirm_a_term_and_a_concept_and_see_it_everywhere(ops):  # noqa: F811
    c, _ = _client(ops)
    concept = _concept(ops)
    before = c.get(f"{API}/ontology/concepts/{TERM}").json()
    assert before["human_verified"] is None and before["subject_kind"] == "term"
    assert before["status"] == "table"

    resp = c.post(f"{API}/ontology/confirmations", json={"kind": "term", "id": TERM})
    assert resp.status_code == 201, resp.text
    mark = resp.json()["human_verified"]
    # accounts off: a person confirmed it, nobody is named
    assert mark["by"] is None and mark["expert"] is False and mark["stale"] is False
    assert mark["at"] and mark["origin"] == "explicit"
    assert (
        c.post(f"{API}/ontology/confirmations", json={"kind": "concept", "id": concept}).status_code
        == 201
    )

    term = c.get(f"{API}/ontology/concepts/{TERM}").json()
    assert term["human_verified"]["at"] == mark["at"]
    assert term["status"] == "table"  # the tier is untouched
    items = {i["id"]: i for i in c.get(f"{API}/ontology/concepts?size=200").json()["items"]}
    assert items[TERM]["human_verified"]["stale"] is False
    assert items[concept]["human_verified"] is not None
    only = c.get(f"{API}/ontology/concepts?verified=yes&size=200").json()
    assert {i["id"] for i in only["items"]} == {TERM, concept}
    assert c.get(f"{API}/ontology/concepts?verified=stale").json()["total"] == 0
    assert c.get(f"{API}/ontology/concepts?verified=maybe").status_code == 400

    nodes = {n["id"]: n for n in c.get(f"{API}/ontology/graph").json()["nodes"]}
    assert nodes[TERM]["human_verified"]["stale"] is False
    summary = c.get(f"{API}/ontology/trust").json()["human_verified"]
    assert summary["verified"] == 2 and summary["stale"] == 0

    history = c.get(f"{API}/ontology/confirmations", params={"kind": "term", "id": TERM}).json()
    assert [h["action"] for h in history["history"]] == ["confirm"]
    assert history["history"][0]["by"] is None


def test_confirm_refuses_unknown_and_repeated(ops):  # noqa: F811
    c, _ = _client(ops)
    bad = c.post(f"{API}/ontology/confirmations", json={"kind": "term", "id": "term-nope"})
    assert bad.status_code == 404 and bad.json()["error"] == "unknown_subject"
    wrong_kind = c.post(f"{API}/ontology/confirmations", json={"kind": "concept", "id": TERM})
    assert wrong_kind.status_code == 404
    assert (
        c.post(f"{API}/ontology/confirmations", json={"kind": "x", "id": TERM}).status_code == 400
    )
    assert (
        c.post(f"{API}/ontology/confirmations", json={"kind": "term", "id": TERM}).status_code
        == 201
    )
    again = c.post(f"{API}/ontology/confirmations", json={"kind": "term", "id": TERM})
    assert again.status_code == 409 and again.json()["error"] == "already_confirmed"


def test_undo_keeps_the_history(ops):  # noqa: F811
    c, _ = _client(ops)
    params = {"kind": "term", "id": TERM}
    assert c.delete(f"{API}/ontology/confirmations", params=params).status_code == 404
    c.post(f"{API}/ontology/confirmations", json=params)
    gone = c.delete(f"{API}/ontology/confirmations", params=params)
    assert gone.status_code == 200 and gone.json()["human_verified"] is None
    assert c.get(f"{API}/ontology/concepts/{TERM}").json()["human_verified"] is None
    history = c.get(f"{API}/ontology/confirmations", params=params).json()["history"]
    assert [h["action"] for h in history] == ["revoke", "confirm"]
    # and it can be confirmed again
    assert c.post(f"{API}/ontology/confirmations", json=params).status_code == 201


def test_confirm_a_relation(ops):  # noqa: F811
    c, _ = _client(ops)
    detail = c.get(f"{API}/ontology/concepts/{TERM}").json()
    rel = next(r for r in detail["relations"])
    assert rel["human_verified"] is None
    resp = c.post(f"{API}/ontology/confirmations", json={"kind": "relation", "id": rel["id"]})
    assert resp.status_code == 201, resp.text
    after = c.get(f"{API}/ontology/concepts/{TERM}").json()
    marked = {r["id"]: r["human_verified"] for r in after["relations"]}
    assert marked[rel["id"]] is not None and marked[rel["id"]]["stale"] is False
    assert c.get(f"{API}/ontology/trust").json()["human_verified"]["relations"] == 1


def test_a_review_decision_is_written_to_the_history(ops):  # noqa: F811
    c, _ = _client(ops)
    cid = _rows(ops)["수납"].concept_id
    concept = f"concept-{cid}"
    resp = c.post(
        f"{API}/review/al:{cid}/decision",
        json={"decision": "accept", "relation": "same", "term_id": "t-customer"},
    )
    assert resp.status_code == 200, resp.text
    params = {"kind": "concept", "id": concept}
    history = c.get(f"{API}/ontology/confirmations", params=params).json()
    assert [(h["action"], h["origin"]) for h in history["history"]] == [("confirm", "decision")]
    # not applied yet: the mark waits for the revision that carries the decision
    assert history["human_verified"] is None
    # a decision is undone in Review, not here
    assert c.delete(f"{API}/ontology/confirmations", params=params).status_code == 404
    assert c.delete(f"{API}/review/al:{cid}/decision").status_code == 200
    history = c.get(f"{API}/ontology/confirmations", params=params).json()["history"]
    assert [h["action"] for h in history] == ["revoke", "confirm"]


def test_contributors_with_accounts_off_name_nobody(ops):  # noqa: F811
    c, _ = _client(ops)
    c.post(f"{API}/ontology/confirmations", json={"kind": "term", "id": TERM})
    body = c.get(f"{API}/contributors").json()
    assert body["accounts"] is False and body["can_manage"] is False
    assert body["people"] == [] and body["total"] == 1 and body["threshold"] == 20
    areas = {a["area"]: a for a in body["areas"]}
    assert set(areas) >= {s["name"] for s in c.get(f"{API}/sources").json()["sources"]}
    assert all(a["people"] == [] and a["experts"] == [] for a in body["areas"])
    assert sum(a["verified"] for a in body["areas"]) == 1
    assert all(a["subjects"] >= a["verified"] for a in body["areas"])
    off = c.put(
        f"{API}/contributors/experts",
        json={"area": "hanbit-docs", "actor": "a@example.com", "expert": True},
    )
    assert off.status_code == 409 and off.json()["error"] == "accounts_off"
    assert c.put(f"{API}/contributors/threshold", json={"value": 5}).json()["threshold"] == 5
    assert c.put(f"{API}/contributors/threshold", json={"value": 0}).status_code == 400


def _answer(
    view, chips, *, owner=(None, ""), question="수납이 뭐야?", answer="수납은 고객입니다 [1]"
):
    """A stored Workbench answer citing *chips*: ``(conversation id, message id)``."""
    from ontology.playground.store import PlaygroundStore

    pg = PlaygroundStore(view)
    pg.owner = owner
    cid = pg.create_conversation("scope", "t")
    pg.add_message(cid, "user", question)
    cited = {
        str(n): {"id": c, "type": "concept", "label": "client text"} for n, c in enumerate(chips, 1)
    }
    mid = pg.add_message(cid, "assistant", answer, citations=cited)
    return cid, str(mid)


def _view(ops):  # noqa: F811
    from ontology.store.db import scoped

    return scoped(ops["store"])


def test_wrong_answer_feedback_becomes_a_review_item(ops):  # noqa: F811
    c, _ = _client(ops)
    concept = _concept(ops)
    cid, mid = _answer(_view(ops), [concept])
    where = {"conversation_id": cid, "message_id": mid}
    right = c.post(f"{API}/playground/feedback", json={"verdict": "right", **where})
    assert right.status_code == 201 and right.json()["review_item"] is None
    resp = c.post(
        f"{API}/playground/feedback",
        json={
            "verdict": "wrong",
            **where,
            "evidence": [{"id": concept}],
            "note": "정의가 다릅니다",
        },
    )
    assert resp.status_code == 201, resp.text
    item_id = resp.json()["review_item"]
    assert item_id.startswith("fb:") and resp.json()["duplicate"] is False
    # the same verdict on the same answer again: the first one, no second item
    again = c.post(f"{API}/playground/feedback", json={"verdict": "wrong", **where})
    assert again.json() == {**resp.json(), "duplicate": True}
    inbox = c.get(f"{API}/review?category=feedback").json()
    [item] = [i for i in inbox["items"] if i["category"] == "feedback"]
    assert item["id"] == item_id
    # the question, the answer and the label are the server's, not the request's
    assert item["feedback"]["question"] == "수납이 뭐야?"
    assert item["feedback"]["answer"] == "수납은 고객입니다 [1]"
    assert item["feedback"]["picks"] == [
        {"id": concept, "label": "수납", "quote": "", "confirmed": False}
    ]
    assert item["feedback"]["reconfirm"] is False and item["evidence"] == []
    assert item["feedback"]["created_by"] == "" and "sender_id" not in item["feedback"]
    # a right answer marks nothing, and no feedback confirms anything
    assert c.get(f"{API}/ontology/concepts/{concept}").json()["human_verified"] is None

    # "the evidence is right": the decider confirms what was picked
    done = c.post(f"{API}/review/{item_id}/decision", json={"decision": "reject"})
    assert done.status_code == 200, done.text
    assert "sender_id" not in done.json()["item"]["feedback"]
    assert c.get(f"{API}/ontology/concepts/{concept}").json()["human_verified"] is not None


def test_feedback_reads_the_stored_answer_and_refuses_what_it_did_not_cite(ops):  # noqa: F811
    """Finding 4: nothing a reviewer reads in a feedback item is text the sender typed
    into the request (apart from the note)."""
    c, _ = _client(ops)
    concept = _concept(ops)
    cid, mid = _answer(_view(ops), [concept])
    where = {"conversation_id": cid, "message_id": mid}
    for forged in (
        {"question": "forged"},
        {"answer": "forged"},
        {"evidence": [{"id": concept, "quote": "forged quote", "document": "forged.pdf"}]},
        {"evidence": [{"concept_id": concept, "concept": "forged"}]},
    ):
        resp = c.post(f"{API}/playground/feedback", json={"verdict": "wrong", **where, **forged})
        assert resp.status_code == 400 and resp.json()["error"] == "invalid_request", forged
    other = c.post(
        f"{API}/playground/feedback",
        json={"verdict": "wrong", **where, "evidence": [{"id": TERM}]},
    )
    assert other.status_code == 400 and other.json()["error"] == "not_cited"
    for missing in ({**where, "message_id": "999999"}, {**where, "conversation_id": "nope"}):
        resp = c.post(f"{API}/playground/feedback", json={"verdict": "wrong", **missing})
        assert resp.status_code == 404 and resp.json()["error"] == "unknown_answer"
    # the user's question is not an answer to give a verdict on
    asked = str(int(mid) - 1)
    resp = c.post(
        f"{API}/playground/feedback", json={"verdict": "wrong", **where, "message_id": asked}
    )
    assert resp.status_code == 404
    assert c.get(f"{API}/review?category=feedback").json()["counts"]["feedback"] == 0


def test_a_cited_quote_is_shown_as_the_model_has_it(ops):  # noqa: F811
    c, _ = _client(ops)
    concept = _concept(ops)
    head = _view(ops).latest_snapshot()
    from ontology.ontology.model import MergedOntology
    from ontology.ontology.trust import grounds

    model = MergedOntology.from_dict(head.model)
    quote = grounds(model, concept)[0]
    row = model.evidence[quote]
    cid, mid = _answer(_view(ops), [quote])
    resp = c.post(
        f"{API}/playground/feedback",
        json={
            "verdict": "wrong",
            "conversation_id": cid,
            "message_id": mid,
            "evidence": [{"id": quote}],
        },
    )
    assert resp.status_code == 201, resp.text
    [item] = c.get(f"{API}/review?category=feedback").json()["items"]
    assert item["evidence"] == [
        {
            "quote": " ".join(row.quote.split()),
            "document": model.documents[row.document].title,
            "path": "",
            "page": row.page,
            "verified": bool(row.verified),
        }
    ]
    # the pick stands for the concept the quote belongs to
    assert item["feedback"]["picks"][0]["id"] == concept
    assert item["concept"]["id"] == concept


def test_feedback_is_limited_per_person(ops, monkeypatch):  # noqa: F811
    from ontology.web import verified_api

    monkeypatch.setattr(verified_api, "FEEDBACK_LIMIT", 2)
    c, _ = _client(ops)
    codes = []
    for _n in range(3):
        cid, mid = _answer(_view(ops), [])
        resp = c.post(
            f"{API}/playground/feedback",
            json={"verdict": "right", "conversation_id": cid, "message_id": mid},
        )
        codes.append(resp.status_code)
    assert codes == [201, 201, 429] and resp.json()["error"] == "rate_limited"


def _applied(ops, concept):  # noqa: F811
    """A review decision that confirms *concept*, applied to the served revision."""
    from ontology.store.decisions import Decision

    head = _view(ops).latest_snapshot(with_model=False)
    cid = concept.removeprefix("concept-")
    made = ops["decisions"].put(Decision("concept", cid, "acknowledge", decided_by="local"))
    ops["decisions"].mark_applied([made], head.revision)
    return cid


def test_feedback_on_confirmed_evidence_asks_for_another_look(ops):  # noqa: F811
    c, _ = _client(ops)
    concept = _concept(ops)
    c.post(f"{API}/ontology/confirmations", json={"kind": "concept", "id": concept})
    cid, mid = _answer(_view(ops), [concept])
    resp = c.post(
        f"{API}/playground/feedback",
        json={
            "verdict": "wrong",
            "conversation_id": cid,
            "message_id": mid,
            "evidence": [{"id": concept}],
        },
    )
    item_id = resp.json()["review_item"]
    item = next(
        i for i in c.get(f"{API}/review?category=feedback").json()["items"] if i["id"] == item_id
    )
    assert item["feedback"]["reconfirm"] is True and item["feedback"]["picks"][0]["confirmed"]
    # still confirmed until a reviewer agrees the evidence is wrong
    assert c.get(f"{API}/ontology/concepts/{concept}").json()["human_verified"] is not None
    assert (
        c.post(f"{API}/review/{item_id}/decision", json={"decision": "accept"}).status_code == 200
    )
    assert c.get(f"{API}/ontology/concepts/{concept}").json()["human_verified"] is None
    history = c.get(
        f"{API}/ontology/confirmations", params={"kind": "concept", "id": concept}
    ).json()
    assert [(h["action"], h["origin"]) for h in history["history"]] == [
        ("revoke", "feedback"),
        ("confirm", "explicit"),
    ]


def test_wrong_evidence_takes_back_a_review_decision_too(ops):  # noqa: F811
    """Finding 2: accepting "the evidence is wrong" removes the mark of a concept that a
    review decision confirmed, and its ``confirmed`` trust status."""
    c, _ = _client(ops)
    concept = _concept(ops)
    _applied(ops, concept)
    before = c.get(f"{API}/ontology/concepts/{concept}").json()
    assert before["human_verified"]["origin"] == "decision" and before["status"] == "confirmed"
    assert c.get(f"{API}/ontology/trust").json()["by_status"]["confirmed"] == 1
    cid, mid = _answer(_view(ops), [concept])
    item_id = c.post(
        f"{API}/playground/feedback",
        json={
            "verdict": "wrong",
            "conversation_id": cid,
            "message_id": mid,
            "evidence": [{"id": concept}],
        },
    ).json()["review_item"]
    assert (
        c.post(f"{API}/review/{item_id}/decision", json={"decision": "accept"}).status_code == 200
    )
    after = c.get(f"{API}/ontology/concepts/{concept}").json()
    assert after["human_verified"] is None and after["status"] != "confirmed"
    assert c.get(f"{API}/ontology/trust").json()["by_status"]["confirmed"] == 0
    assert c.get(f"{API}/ontology/concepts?status=confirmed").json()["total"] == 0


def test_taking_back_follows_the_mark_that_stands(ops):  # noqa: F811
    """Findings 1 and 7: an explicit confirmation is taken back here even when a review
    decision confirms the concept too; the decision's mark stays, and is undone in Review."""
    c, _ = _client(ops)
    concept = _concept(ops)
    params = {"kind": "concept", "id": concept}
    assert c.post(f"{API}/ontology/confirmations", json=params).status_code == 201
    _applied(ops, concept)
    gone = c.delete(f"{API}/ontology/confirmations", params=params)
    assert gone.status_code == 200, gone.text
    assert gone.json()["human_verified"]["origin"] == "decision"
    again = c.delete(f"{API}/ontology/confirmations", params=params)
    assert again.status_code == 409 and again.json()["error"] == "decided_in_review"
    history = c.get(f"{API}/ontology/confirmations", params=params).json()["history"]
    assert [(h["action"], h["origin"]) for h in history] == [
        ("revoke", "explicit"),
        ("confirm", "explicit"),
    ]


def test_confirm_refuses_what_changed_since_it_was_read(ops):  # noqa: F811
    """Finding 6: the page names the revision it shows; a subject that is not the same in
    the newest one is not confirmed."""
    c, _ = _client(ops)
    head = _view(ops).latest_snapshot(with_model=False).revision
    stale = c.post(
        f"{API}/ontology/confirmations", json={"kind": "term", "id": TERM, "revision": head + 7}
    )
    assert stale.status_code == 409 and stale.json()["error"] == "changed_since_viewed"
    assert stale.json()["revision"] == head
    assert c.get(f"{API}/ontology/concepts/{TERM}").json()["human_verified"] is None
    ok = c.post(
        f"{API}/ontology/confirmations", json={"kind": "term", "id": TERM, "revision": head}
    )
    assert ok.status_code == 201, ok.text


def test_feedback_validation(ops):  # noqa: F811
    c, _ = _client(ops)
    assert c.post(f"{API}/playground/feedback", json={"verdict": "maybe"}).status_code == 400
    assert c.post(f"{API}/playground/feedback", json={"verdict": "wrong"}).status_code == 400
    cid, mid = _answer(_view(ops), [])
    many = [{"id": f"c{i}"} for i in range(40)]
    resp = c.post(
        f"{API}/playground/feedback",
        json={"verdict": "wrong", "conversation_id": cid, "message_id": mid, "evidence": many},
    )
    assert resp.status_code == 400


def test_agents_see_the_mark_over_mcp_rest_and_openapi(svc):  # noqa: F811
    c, token, llm = svc
    listed = c.get("/api/ontology/concepts?size=200").json()["items"]
    target = next(i for i in listed if i["id"].startswith("concept-"))
    kind = c.get(f"/api/ontology/concepts/{target['id']}").json()["subject_kind"]
    made = c.post("/api/ontology/confirmations", json={"kind": kind, "id": target["id"]})
    assert made.status_code == 201, made.text

    found = _tool(c, token, "search_concepts", {"query": target["name"]})["structuredContent"]
    hit = next(i for i in found["items"] if i["id"] == target["id"])
    assert hit["human_verified"]["stale"] is False and hit["human_verified"]["by"] is None
    detail = c.get(f"{REST}/concepts/{target['id']}", headers=_auth(token)).json()
    assert detail["human_verified"]["at"] == hit["human_verified"]["at"]
    others = [i for i in found["items"] if i["id"] != target["id"]]
    assert all(i["human_verified"] is None for i in others)

    spec = c.get(f"{REST}/openapi.json").json()
    schemas = spec["components"]["schemas"]
    assert set(schemas["HumanVerified"]["properties"]) >= {"by", "at", "expert", "stale"}
    assert "human_verified" in schemas["ConceptHit"]["properties"]
    assert "human_verified" in schemas["Citation"]["properties"]
    assert "evidence_basis" in str(schemas["VerifyResult"])


def test_claim_check_reports_confirmed_evidence(svc):  # noqa: F811
    c, token, llm = svc
    first = c.post("/api/verify", json={"statement": CLAIM}).json()
    assert first["verdict"] == "supported"
    assert first["evidence_basis"]["basis"] == "model"
    cited = first["citations"][0]["concept"]
    concept = next(x for x in first["concepts"] if x["label"] == cited)
    kind = c.get(f"/api/ontology/concepts/{concept['id']}").json()["subject_kind"]
    made = c.post("/api/ontology/confirmations", json={"kind": kind, "id": concept["id"]})
    assert made.status_code == 201
    if kind == "term":
        # finding 10: a Term's confirmation covers its tables and columns, not the quotes
        # of the document concept folded into it
        still = c.post("/api/verify", json={"statement": CLAIM}).json()
        assert still["evidence_basis"]["basis"] == "model"
        assert still["citations"][0]["human_verified"] is None
        assert "confirmed_by_person" not in llm.calls[-1][-1]["content"]
        _, model = c.app.state.api.snapshot()
        folded = next(m.concept_local for m in model.merges if m.term_local == concept["id"])
        made = c.post("/api/ontology/confirmations", json={"kind": "concept", "id": folded})
        assert made.status_code == 201, made.text
    again = c.post("/api/verify", json={"statement": CLAIM}).json()
    assert again["evidence_basis"] == {"total": 1, "confirmed": 1, "basis": "confirmed"}
    assert again["citations"][0]["human_verified"]["stale"] is False
    assert '"confirmed_by_person": true' in llm.calls[-1][-1]["content"]
    over_mcp = _tool(c, token, "verify_claim", {"statement": CLAIM})["structuredContent"]
    assert over_mcp["evidence_basis"]["basis"] == "confirmed"
