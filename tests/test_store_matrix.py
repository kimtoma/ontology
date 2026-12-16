# SPDX-License-Identifier: MIT
"""The whole store API on both backends (SQLite and Postgres): the groups the older
store tests do not reach through the shared ``store`` fixture."""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from ontology.playground.store import IndexRow, PlaygroundStore
from ontology.store.accounts import Accounts
from ontology.store.agent_proposals import AgentProposals, Proposal
from ontology.store.agent_tokens import AgentTokens
from ontology.store.alignments import AlignmentRecord, AlignmentStore
from ontology.store.backend import IntegrityError, savepoint
from ontology.store.db import ApprovalUnchanged, ProjectNotArchived
from ontology.store.documents import ConceptRecord, DocumentStore, EvidenceRecord, RelationRecord
from ontology.store.evaluation import DuplicateClaim, EvalStore, RunInProgress


@dataclass
class C:
    index: int
    text: str
    section_path: str = ""
    page: int | None = None
    kind: str = "text"
    tokens: int = 3


class FakeModel:
    structured_sources = ("sheet",)
    documents_sources = ("docs",)

    def to_dict(self):
        return {"concepts": [{"name": "계약"}]}

    def counts(self):
        return {"concepts": 1}


def test_snapshots_and_publish_approval(store):
    run = store.create_run(kind="build", source_id=None)
    assert store.latest_revision() is None and store.latest_snapshot() is None
    r1 = store.save_snapshot(run.id, FakeModel(), created_by="kim")
    r2 = store.save_snapshot(run.id, FakeModel())
    assert (r1, r2) == (1, 2) and store.latest_revision() == 2
    assert store.previous_revision(2) == 1 and store.previous_revision(1) is None
    snap = store.get_snapshot(1)
    assert snap.model == {"concepts": [{"name": "계약"}]} and snap.created_by == "kim"
    assert [s.revision for s in store.list_snapshots()] == [2, 1]
    count, top, created = store.snapshot_stamp()
    assert (count, top) == (2, 2) and created
    assert [s for _, s in store.list_snapshot_sources()][0] == snap.sources
    assert store.get_publish_state() == (False, None)
    assert store.set_publish_approval(True, by="kim") == 2
    assert store.get_publish_state() == (True, 2)
    with pytest.raises(ApprovalUnchanged):
        store.set_publish_approval(True, by="kim")
    r3 = store.save_snapshot(run.id, FakeModel(), base_revision=-1)
    assert store.get_snapshot(r3).base_revision == 2
    assert store.set_published_revision(r3, expected=2, by="lee", require_latest=True)
    assert not store.set_published_revision(1, expected=2, by="lee")
    with pytest.raises(ValueError):
        store.set_published_revision(99, expected=3, by="lee")
    assert store.get_snapshot(r3).published_by == "lee"
    assert store.set_publish_approval(False, by="kim") is None


def test_project_lifecycle_and_delete_with_everything(store):
    p = store.create_project("beta", name="Beta")
    with pytest.raises(ValueError, match="already exists"):
        store.create_project("beta")
    assert [x.slug for x in store.list_projects()][0] == "default"
    assert [x.slug for x in store.list_projects()] == ["default", "beta"]
    store.rename_project("beta", name="Beta 2", description="d")
    src = p.add_source(name="a", kind="files", locator="{}")
    run = p.create_run(kind="build", source_id=src.id)
    store.start_step(run.id, "load")
    p.save_snapshot(run.id, FakeModel())
    p.agent_tokens().create("t")
    p.playground().create_conversation("s", "hello")
    p.evaluation().add_item("claim", "supported")
    assert store.project_delete_impact("beta")["revisions"] == 1
    with pytest.raises(ProjectNotArchived):
        store.delete_project("beta")
    store.archive_project("beta")
    assert [x.slug for x in store.list_projects()] == ["default"]
    assert store.delete_project("beta") == {"sources": 1, "revisions": 1, "runs": 1}
    assert store.get_project("beta") is None
    assert store.get_run(run.id) is None and store.get_steps(run.id) == []


def test_source_side_tables(store):
    src = store.add_source(name="a", kind="files", locator="{}")
    stamp = store.set_file_manifest(src.id, {"files": ["x"]})
    assert store.get_file_manifest(src.id) == {"files": ["x"]}
    assert store.get_file_manifest_stamp(src.id) == stamp
    store.set_file_manifest(src.id, {"files": []})
    store.set_source_profile(src.id, {"p": 1}, {"l": 2})
    store.stamp_source_profile(src.id, "k")
    assert store.get_source_profile(src.id)["lineage"] == {"l": 2, "load_key": "k"}
    store.set_detected_grade(src.id, "S", {"f": 1})
    store.set_detection_incomplete(src.id, "failed")
    assert store.get_source_grade(src.id)["detected"] is None
    assert store.confirm_source_grades({src.id: "C"}, by="kim") == {src.id: None}
    assert store.list_source_grades()[src.id]["confirmed"] == "C"
    store.set_semantic_baseline(src.id, {"b": 1})
    store.set_pending_invalidation(src.id, {"p": 1})
    assert store.get_semantic_baseline(src.id) == {"b": 1}
    assert store.get_pending_invalidation(src.id) == {"p": 1}
    store.set_pending_invalidation(src.id, None)
    assert store.get_pending_invalidation(src.id) is None
    store.set_locator(src.id, "{1}")
    store.set_catalog_database_id(src.id, "c1")
    got = store.get_source("a")
    assert got.locator == "{1}" and got.catalog_database_id == "c1"
    assert [s.name for s in store.list_all_sources()] == ["a"]
    run = store.create_run(kind="build", source_id=src.id)
    store.start_step(run.id, "align.x")
    store.finish_step(run.id, "align.x", status="succeeded", detail={"term_id": "t1"})
    store.start_step(run.id, "align.y")
    store.finish_step(run.id, "align.y", status="succeeded", detail={"other": 1})
    step = store.last_succeeded_step("build", "align.", "term_id")
    assert step is not None and step.name == "align.x"
    assert store.last_succeeded_step("build", "align.", "nope") is None
    assert store.last_succeeded_step("build", "zzz", "term_id") is None
    store.reset_steps(run.id, ["align.x"])
    assert store.get_steps(run.id)[0].status == "pending"
    store.delete_source(src.id)
    assert store.get_file_manifest(src.id) is None


def test_documents_concepts_relations_evidence(store):
    src = store.add_source(name="docs", kind="documents", locator="{}")
    docs = DocumentStore(store)
    row, replaced = docs.replace_document(
        source_id=src.id, path="a.md", title="A", mime="text/markdown", engine="x",
        sha256="s1", size=10, pages=None, chunks=[C(0, "첫째"), C(1, "둘째", page=2)],
    )  # fmt: skip
    assert replaced == 0 and docs.find_document(src.id, "s1").id == row.id
    docs.touch_document(row.id, "b.md")
    docs.set_reader_fingerprint(row.id, "fp")
    chunks = docs.chunks_for_document(row.id)
    assert [c.text for c in chunks] == ["첫째", "둘째"] and chunks[1].page == 2
    docs.set_chunk_extraction(chunks[0].id, {"x": 1}, {"d": 1})
    docs.set_chunk_failure(chunks[1].id, {"err": "e"})
    assert docs.chunks_for_document(row.id)[0].extraction == {"x": 1}
    assert [c.id for c in docs.chunks_for_source(src.id)] == [c.id for c in chunks]
    concepts = [
        ConceptRecord("계약", "entity", evidence=[EvidenceRecord(chunks[0].id, "첫째", True)]),
        ConceptRecord("고객", "entity", evidence=[EvidenceRecord(chunks[1].id, "둘째", False)]),
        ConceptRecord("Zed", "entity"),
    ]
    rels = [
        RelationRecord("계약", "has", "고객", evidence=[EvidenceRecord(chunks[0].id, "q", True)])
    ]
    counts = docs.replace_ontology(src.id, concepts, rels)
    assert counts == {"concepts": 3, "relations": 1, "evidence": 3}
    listed = docs.list_concepts(src.id)
    assert [c.name for c in listed][:2] == ["계약", "고객"]  # evidence count desc, then name
    assert isinstance(listed[0].verified_count, int) and listed[0].verified_count == 1
    got = docs.get_concept(listed[0].id)
    assert got.evidence_count == 1 and isinstance(got.verified_count, int)
    assert docs.concept_evidence(listed[0].id)[0]["quote"] == "첫째"
    assert docs.list_relations(src.id)[0].subject == "계약"
    assert docs.evidence_stats(src.id) == {"total": 3, "verified": 2}
    assert isinstance(docs.evidence_stats(src.id)["verified"], int)
    assert docs.concept_documents(src.id)["계약"] == {"b.md"}
    assert len(docs.evidence_rows(src.id)) == 3
    ident = docs.ontology_identity(src.id)
    assert docs.replace_ontology(src.id, concepts[:2], rels)["concepts"] == 2
    assert docs.ontology_identity(src.id) != ident
    again, replaced = docs.replace_document(
        source_id=src.id, path="b.md", title="A2", mime="m", engine="x", sha256="s2",
        size=1, pages=1, chunks=[],
    )  # fmt: skip
    assert replaced == 1 and [d.path for d in docs.list_documents(src.id)] == ["b.md"]
    assert docs.delete_documents([again.id]) == 1 and docs.delete_documents([]) == 0


def test_alignments_previews_and_aliases(store):
    src = store.add_source(name="docs", kind="documents", locator="{}")
    docs = DocumentStore(store)
    docs.replace_ontology(src.id, [ConceptRecord("계약", "entity")], [])
    cid = docs.list_concepts(src.id)[0].id
    aligns = AlignmentStore(store)
    rec = AlignmentRecord(
        src.id, cid, "계약", "same", "r1", term_id="t1", term_name="Term",
        similarity=0.5, confidence=0.9, judged={"relation": "none"},
        applied={"description_set": True, "term_id": "t1", "description": ""},
    )  # fmt: skip
    put = aligns.put(rec)
    assert put.id and put.similarity == 0.5 and put.judged == {"relation": "none"}
    assert aligns.get(cid).term_id == "t1" and len(aligns.list(src.id)) == 1
    assert len(aligns.review_rows()) == 1
    aligns.set_applied(put.id, {"term_id": "t1"})
    prev = aligns.put(AlignmentRecord(src.id, cid, "계약", "related", "r1", dry_run=True))
    assert prev.id and aligns.get(cid, preview=True).relation == "related"
    assert aligns.list(src.id, preview=True)[0].relation == "related"
    assert isinstance(aligns.count_term_embeddings(), int)
    aligns.put_term_embedding("t1", "sha", "m", [0.1, 0.2])
    aligns.put_term_embedding("t1", "sha", "m", [0.3])
    assert aligns.count_term_embeddings() == 1
    aligns.record_alias_additions("t1", ["a", "b"], run_id="r1", concepts=["c"], source_id=src.id)
    aligns.record_alias_additions("t1", ["a"], run_id="r2")
    aligns.mark_aliases_removed("t1", ["b"])
    assert sorted(aligns.alias_additions("t1")["t1"]) == ["a", "b"]
    assert [x["alias"] for x in aligns.alias_provenance(live=True)["t1"]] == ["a"]
    aligns.reassign_alias_source("t1", "a", src.id)
    aligns.add_pending_refresh("t1", "why")
    aligns.add_pending_refresh("t1", "again")
    assert aligns.pending_refreshes() == ["t1"]
    aligns.clear_pending_refresh("t1")
    aligns.set_applied(put.id, {"term_id": "t1", "description_set": True, "description": ""})
    assert "t1" in aligns.auto_descriptions()
    assert aligns.settle_legacy_descriptions({"t1": "text"}) == 1
    aligns.delete(cid)
    assert aligns.get(cid) is None


def test_agent_tokens_calls_and_usage(store):
    tokens = AgentTokens(store)
    raw, tok = tokens.create("bot", expires_days=1, created_by="usr", scopes=("read", "propose"))
    assert tokens.lookup(raw).id == tok.id and tok.scopes == ("read", "propose")
    tokens.touch(tok.id)
    for i in range(3):
        tokens.record_call(tok.id, "mcp" if i else "rest", "tool", bool(i), 10 + i)
    use = tokens.usage()
    assert use["total"] == 3 and use["ok"] == 2 and isinstance(use["ok"], int)
    assert use["by_tool"][0]["avg_ms"] in (11, 12) and isinstance(use["by_tool"][0]["avg_ms"], int)
    assert use["by_token"][0]["by_surface"] == {"mcp": 2, "rest": 1}
    assert len(use["by_day"]) == 1 and tokens.usage(days=1)["total"] == 3
    raw2, _ = tokens.rotate(tok.id, created_by="x")
    assert tokens.lookup(raw) is None and tokens.lookup(raw2) is not None
    assert tokens.revoke(tok.id).status == "revoked" and tokens.lookup(raw2) is None
    assert [t.id for t in tokens.list_tokens()] == [tok.id]


def test_agent_proposals_duplicates_and_reopen(store):
    props = AgentProposals(store)

    def make(fp="f1", token="tok"):
        return Proposal(
            kind="synonym", concept_id="c1", token_id=token, fingerprint=fp, payload={"a": 1}
        )

    first, outcome = props.add(make())
    assert outcome == "created"
    assert props.add(make())[1] == "duplicate"
    assert props.add(make("f2"), quota=1)[1] == "quota"
    assert props.decide(first.id, "rejected", decided_by="kim")
    assert props.add(make())[1] == "rejected"
    props_second = props.add(make("f3"))[0]
    # reopening 'first' would duplicate nothing, but reopening after a same-fingerprint pending
    assert props.reopen(first.id) is True
    assert props.add(make("f4"))[1] == "created"
    assert props.decide(first.id, "accepted", decided_by="kim")
    again = props.add(make())[0]  # fingerprint f1 pending again (first is accepted)
    assert again.id != first.id
    assert props.reopen(first.id) is False  # unique violation: caught inside the transaction
    assert props.get(first.id).status == "accepted"
    assert props.count_pending("tok") == 3
    assert props.concept_counts("c1") == {"pending_proposals": 3, "open_conflicts": 0}
    assert len(props.list("pending")) == 3 and props_second.id


def test_eval_set_and_runs(store):
    ev = EvalStore(store)
    ev.add_item("a is b", "supported", created_by="k")
    with pytest.raises(DuplicateClaim):
        ev.add_item("a is b", "supported")
    out = ev.import_items(
        [{"claim": "a is b", "expected": "supported"}, {"claim": "c", "expected": "not_found"}]
    )
    assert (out["added"], out["skipped"]) == (1, 1)
    assert [i["claim"] for i in ev.list_items()] == ["a is b", "c"]
    run = ev.start_run(1, 2, "kim")
    with pytest.raises(RunInProgress):
        ev.start_run(1, 2)
    res = {"item_id": "i", "claim": "a", "expected": "supported", "verdict": "supported"}
    ev.record_result(run["id"], res)
    ev.record_result(run["id"], {**res, "verdict": "contradicted"})  # replaced
    ev.record_result(run["id"], {**res, "item_id": "j"})
    assert [r["item_id"] for r in ev.results(run["id"])] == ["i", "j"]
    assert ev.get_run(run["id"])["done"] == 2
    assert ev.running()["id"] == run["id"]
    assert ev.finish_run(run["id"], "succeeded", metrics={"m": 1}) is True
    assert ev.finish_run(run["id"], "failed") is False
    second = ev.start_run(1, 2)
    assert ev.previous_succeeded(second)["id"] == run["id"]
    assert ev.latest_run(1, "succeeded")["id"] == run["id"]
    if store.shared:  # the owner's heartbeat decides: backdate it
        assert ev.sweep() == 0
        with store._conn() as conn:
            conn.execute("UPDATE eval_runs SET heartbeat_at = '2000-01-01T00:00:00.000+00:00'")
    assert ev.sweep() == 1 and [r["id"] for r in ev.list_runs()][0] == second["id"]
    assert ev.delete_item(ev.list_items()[0]["id"])


def test_playground_store(store):
    pg = PlaygroundStore(store)
    scope = "s"
    pg.replace_index(
        scope,
        [
            IndexRow("e1", "concept", "sha", [0.5, 0.25], "m"),
            IndexRow("e2", "concept", "sha", None, "m"),
        ],
        revision=3,
        model="m",
    )
    pg.replace_index(
        scope, [IndexRow("e1", "concept", "sha", [0.5, 0.25], "m")], revision=4, model="m"
    )
    assert pg.index_meta(scope)["revision"] == 4 and pg.index_meta(scope)["elements"] == 1
    assert pg.index_rows(scope)["e1"].embedding == [0.5, 0.25]
    pg.owner = ("usr1", "Kim")
    c1 = pg.create_conversation(scope, "one")
    c2 = pg.create_conversation(scope, "two")
    mid = pg.add_message(c1, "user", "hi", mode="sql")
    pg.add_message(c1, "assistant", "yo", citations={"a": 1}, incomplete=True)
    assert isinstance(mid, int)
    rows = pg.list_conversations(scope)
    assert [r["id"] for r in rows] == [c1, c2]  # newest update first
    assert (
        rows[0]["messages"] == 2 and rows[0]["modes"] == ["chat", "sql"] and "rowid" not in rows[0]
    )
    assert pg.list_conversations(scope, viewer="usr1")[0]["owner_id"] == "usr1"
    assert pg.list_conversations(scope, viewer="other") == []
    assert pg.update_conversation(c1, title="renamed", visibility="project")
    assert pg.list_conversations(scope, viewer="other")[0]["title"] == "renamed"
    assert "rowid" not in pg.get_conversation(c1)
    assert [m["content"] for m in pg.messages(c1)] == ["hi", "yo"] and pg.messages(c1)[1][
        "incomplete"
    ]
    # an ownerless conversation list prunes with a null-safe owner match
    anon = PlaygroundStore(store)
    a1 = anon.create_conversation(scope, "anon")
    assert anon.get_conversation(a1)["visibility"] == "project"
    assert pg.adopt_scope("new") == 3
    assert pg.delete_conversation(c2) and not pg.delete_conversation(c2)
    with pytest.raises(KeyError):
        pg.add_message("nope", "user", "x")


def test_conversation_pruning_keeps_the_newest_per_owner(store, monkeypatch):
    from ontology.playground import store as pstore

    monkeypatch.setattr(pstore, "MAX_CONVERSATIONS", 2)
    anon, owned = PlaygroundStore(store), PlaygroundStore(store)
    owned.owner = ("u", "U")
    ids = [anon.create_conversation("s", f"a{i}") for i in range(3)]
    mine = [owned.create_conversation("s", f"o{i}") for i in range(3)]
    left = {r["id"] for r in anon.list_conversations("s", limit=10)}
    assert left == set(ids[1:]) | set(mine[1:])


def test_playground_checks(store):
    from ontology.playground.checks import CheckStore

    checks = CheckStore(store)
    first = checks.put("chat", "q?", {"cited": []}, "kim")
    again = checks.put("chat", "q?", {"cited": [1]}, "lee")
    assert (
        again["id"] == first["id"] and again["expect"] == {"cited": [1]} and again["last"] is None
    )
    checks.record(first["id"], 2, {"status": "pass", "cited": 0})
    assert checks.list()[0]["last"]["status"] == "pass"
    assert checks.delete(first["id"]) and checks.list() == []


def test_accounts_matrix(store):
    acc = Accounts(store)
    user = acc.create_user("Kim@Example.com", password="correct horse battery", is_admin=True)
    assert user.email == "kim@example.com" and user.has_password is True and user.is_admin is True
    assert acc.by_email("KIM@EXAMPLE.COM").id == user.id
    assert acc.verify_password("Kim@Example.com", "correct horse battery").id == user.id
    from ontology.store.accounts import AccountError

    with pytest.raises(AccountError, match="exists"):
        acc.create_user("kim@example.com")
    nopw = acc.create_user("lee@example.com")
    assert nopw.has_password is False
    assert [u.email for u in acc.list_users()] == ["kim@example.com", "lee@example.com"]
    raw, _ = acc.create_session(user.id, ip="1.2.3.4")
    assert acc.lookup_session(raw)[1].id == user.id
    assert acc.revoke_all_for_user(user.id) == 1 and acc.lookup_session(raw) is None
    token, _ = acc.issue_token(nopw.id, "invite")
    assert acc.peek_token(token, ("invite",)).id == nopw.id
    assert acc.consume_token(token, ("invite",), new_password="another long pass").id == nopw.id
    assert acc.consume_token(token, ("invite",)) is None
    acc.sso_put_state("st", "oidc", {"a": 1}, ttl=__import__("datetime").timedelta(minutes=5))
    assert acc.sso_live_states() == 1 and acc.sso_take_state("st", "oidc") == {"a": 1}
    assert acc.link_sso(nopw.id, "iss", "sub").sso_subject == "sub"
    assert acc.by_sso("iss", "sub").id == nopw.id
    with pytest.raises(AccountError, match="linked"):
        acc.link_sso(user.id, "iss", "sub")
    acc.add_member(store.default_project_id, user.id, "owner")
    acc.add_member(store.default_project_id, nopw.id, "viewer")
    with pytest.raises(AccountError, match="already a member"):
        acc.add_member(store.default_project_id, nopw.id, "viewer")
    with pytest.raises(AccountError, match="at least one owner"):
        acc.set_role(store.default_project_id, user.id, "viewer")
    assert [m["email"] for m in acc.list_members(store.default_project_id)] == [
        "kim@example.com",
        "lee@example.com",
    ]
    assert acc.list_members(store.default_project_id)[0]["has_password"] is True
    assert acc.projects_of(user.id) == [(store.default_project_id, "owner")]
    acc.record("login", user_id=user.id, project_id=store.default_project_id)
    acc.record("cli.thing", actor="cli")
    assert acc.audit_actions() == ["cli.thing", "login"]
    log = acc.list_audit(limit=5)
    assert [e["action"] for e in log] == ["cli.thing", "login"] and log[1][
        "actor"
    ] == "kim@example.com"
    assert acc.list_audit(user_id=user.id)[0]["action"] == "login"
    assert acc.disable(user.id).active is False
    assert acc.set_clearance(user.id, "C").clearance == "C"


def test_leases_pid_and_database_clock_paths(store):
    token = store.acquire_leases(["a", "b"], "build")
    assert store.lease_holder("a")["operation"] == "build"
    from ontology.store.db import SourceBusy

    with pytest.raises(SourceBusy):
        store.acquire_leases(["b"], "export")
    assert store.heartbeat_lease(token)
    store.release_lease(token)
    assert store.lease_holder("a") is None
    with store.lease(["a"], "build") as lease:
        assert store.still_mine(lease)


def test_constraint_errors_are_integrity_errors_on_both_drivers(store):
    with pytest.raises(IntegrityError):
        store.add_source(name="x", kind="bogus", locator="{}")  # type: ignore[arg-type]
    with pytest.raises(IntegrityError):
        with store._conn() as conn:
            conn.execute(
                "INSERT INTO runs (id, kind, status, project_id) VALUES ('r', 'build', 'running', 'nope')"
            )
    with store._immediate() as conn:
        with pytest.raises(IntegrityError), savepoint(conn):
            conn.execute("INSERT INTO store_meta (key, value) VALUES (NULL, NULL)")
        conn.execute("SELECT 1").fetchone()  # the transaction is still usable
