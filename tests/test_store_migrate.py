# SPDX-License-Identifier: MIT
"""``onto store migrate --to postgres``: a populated SQLite store is copied into an empty
Postgres store and every public read gives the same answer from both."""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import asdict, is_dataclass
from datetime import timedelta

import pytest
from conftest import PG_HOST, PG_PORT, PG_UP, make_pg_backend
from typer.testing import CliRunner

from ontology.cli import app as cli_app
from ontology.ontology import model as merged
from ontology.playground.checks import CheckStore
from ontology.playground.store import IndexRow, PlaygroundStore
from ontology.store import accounts as acc
from ontology.store.accounts import Accounts
from ontology.store.agent_proposals import AgentProposals, Proposal
from ontology.store.alignments import AlignmentRecord, AlignmentStore
from ontology.store.confirmations import Confirmation, Confirmations, Feedback
from ontology.store.db import Store
from ontology.store.decisions import Decision, DecisionStore
from ontology.store.documents import ConceptRecord, DocumentStore, EvidenceRecord, RelationRecord
from ontology.store.evaluation import EvalStore
from ontology.store.migrate import MigrateError, copy_store, table_counts
from ontology.store.pg_schema import PG_TABLE_ORDER

pytestmark = pytest.mark.skipif(not PG_UP, reason=f"no Postgres on :{PG_PORT}")
runner = CliRunner()


class C:
    def __init__(self, index, text, page=None):
        self.index, self.text, self.page = index, text, page
        self.section_path, self.kind, self.tokens = "", "text", 3


def _populate(store: Store) -> None:
    """Rows in every table the public API can reach."""
    accounts = Accounts(store)
    kim = accounts.create_user(
        "Kim@Example.com", name="Kim", password="correct horse battery", is_admin=True
    )
    lee = accounts.create_user("lee@example.com", name="Lee")
    accounts.create_session(kim.id, ip="1.2.3.4", user_agent="pytest")
    accounts.issue_token(lee.id, "invite")
    accounts.sso_put_state("state", "oidc", {"a": 1}, ttl=timedelta(minutes=5))
    accounts.link_sso(lee.id, "https://idp", "sub-1")
    accounts.set_clearance(lee.id, "C")
    beta = store.create_project("beta", name="Beta")
    accounts.add_member(store.default_project_id, kim.id, "owner")
    accounts.add_member(beta.id, kim.id, "owner")
    accounts.add_member(beta.id, lee.id, "viewer")
    accounts.record("login", user_id=kim.id, project_id=store.default_project_id, ip="1.2.3.4")
    accounts.record("cli.thing", actor="cli", detail={"k": "é"})
    tokens = beta.agent_tokens()
    raw, tok = tokens.create("bot", scopes=("read", "propose"), expires_days=3)
    for i in range(4):
        tokens.record_call(tok.id, "mcp" if i % 2 else "rest", "tool", bool(i), 10 + i)
    store.set_meta("custom", "value")
    # sources, runs, steps, snapshots, side tables
    docs_src = store.add_source(name="docs", kind="documents", locator="{}")
    files_src = beta.add_source(name="sheet", kind="files", locator="{}")
    store.set_file_manifest(files_src.id, {"files": ["a.csv"]})
    store.set_source_profile(files_src.id, {"p": 1}, {"l": 2})
    store.set_detected_grade(files_src.id, "S", {"f": 1})
    store.confirm_source_grades({files_src.id: "C"}, by="kim")
    store.set_semantic_baseline(files_src.id, {"b": 1})
    for source in (docs_src, files_src):
        run = store.create_run(kind="build", source_id=source.id, params={"x": "é"})
        store.start_step(run.id, "load")
        store.finish_step(run.id, "load", status="succeeded", detail={"n": 1})
        store.start_step(run.id, "align")
        store.update_run(run.id, status="succeeded")
    wide = store.create_run(kind="build", source_id=None)
    store.update_run(wide.id, status="succeeded")
    for _ in range(2):
        store.save_snapshot(wide.id, merged.build("default"), created_by="kim")
    beta_run = beta.create_run(kind="build", source_id=None)
    beta.update_run(beta_run.id, status="succeeded")
    beta.save_snapshot(beta_run.id, merged.build("beta"))
    store.set_publish_approval(True, by="kim")
    # documents / chunks / concepts / relations / evidence / alignments
    docs = DocumentStore(store)
    row, _ = docs.replace_document(
        source_id=docs_src.id, path="a.md", title="A", mime="text/markdown", engine="x",
        sha256="s1", size=10, pages=2, chunks=[C(0, "첫째"), C(1, "둘째", page=2)],
    )  # fmt: skip
    chunks = docs.chunks_for_document(row.id)
    docs.set_chunk_extraction(chunks[0].id, {"x": 1}, {"d": 1})
    docs.replace_ontology(
        docs_src.id,
        [
            ConceptRecord("계약", "entity", evidence=[EvidenceRecord(chunks[0].id, "첫째", True)]),
            ConceptRecord("고객", "entity", evidence=[EvidenceRecord(chunks[1].id, "둘째", False)]),
        ],
        [RelationRecord("계약", "has", "고객", evidence=[EvidenceRecord(chunks[0].id, "q", True)])],
    )
    concept = docs.list_concepts(docs_src.id)[0]
    aligns = AlignmentStore(store)
    aligns.put(
        AlignmentRecord(
            docs_src.id, concept.id, concept.name, "same", "r1", term_id="t1", similarity=0.5,
            confidence=0.75, candidates=[{"t": 1}], judged={"relation": "none"},
        )
    )  # fmt: skip
    aligns.put(
        AlignmentRecord(docs_src.id, concept.id, concept.name, "related", "r1", dry_run=True)
    )
    aligns.put_term_embedding("t1", "sha", "m", [0.25, 0.5])
    aligns.record_alias_additions("t1", ["alias"], run_id="r1", concepts=["c"])
    aligns.add_pending_refresh("t1", "why")
    DecisionStore(store).put(Decision("concept", concept.id, "acknowledge", note="ok"))
    DecisionStore(beta).put(Decision("concept", "x", "acknowledge"))
    # evaluation, playground, proposals
    ev = EvalStore(store)
    ev.add_item("Kim is a person", "supported", created_by="kim")
    ev.add_item("Lee is a cat", "contradicted")
    run = ev.start_run(1, 2, "kim")
    for i, item in enumerate(ev.list_items()):
        ev.record_result(
            run["id"],
            {"item_id": item["id"], "claim": item["claim"], "expected": item["expected"],
             "verdict": "supported", "citations": [{"i": i}], "fabricated": i, "ms": 5},
        )  # fmt: skip
    ev.finish_run(run["id"], "succeeded", metrics={"accuracy": 0.5})
    pg = PlaygroundStore(store)
    pg.owner = (kim.id, "Kim")
    pg.replace_index("s", [IndexRow("e1", "concept", "sha", [0.5, 0.25], "m"), IndexRow("e2", "concept", "sha", None, "m")], revision=1, model="m")  # fmt: skip
    first = pg.create_conversation("s", "one")
    second = pg.create_conversation("s", "two")
    pg.add_message(first, "user", "hi", mode="sql")
    pg.add_message(first, "assistant", "yo", citations={"a": 1}, incomplete=True)
    pg.add_message(second, "user", "hello")
    CheckStore(store).put("chat", "q?", {"cited": []}, "kim")
    props = AgentProposals(store)
    props.add(Proposal(kind="synonym", concept_id=concept.id, token_id="tok", fingerprint="f1"))
    decided, _ = props.add(Proposal(kind="definition", concept_id=concept.id, token_id="tok", fingerprint="f2"))  # fmt: skip
    props.decide(decided.id, "accepted", decided_by="kim")
    marks = Confirmations(store, store.default_project_id)
    marks.record(Confirmation("term", "t-customer", actor="kim", user_id=kim.id, at="2026-12-01T00:00:00+00:00", revision=1, fingerprint="fp", area="s", label="Customer", note="ok"))  # fmt: skip
    marks.record(Confirmation("term", "t-customer", action="revoke", actor="kim", at="2026-12-02T00:00:00+00:00"))  # fmt: skip
    marks.record(Confirmation("relation", "a|related|b", actor="kim", agent_assisted=True, at="2026-12-03T00:00:00+00:00"))  # fmt: skip
    marks.designate("s", "kim", by="kim")
    marks.set_expert_threshold(7)
    wrong = marks.add_feedback(Feedback("wrong", "q?", "a", evidence=[{"concept_id": "c1", "quote": "인용"}], created_by="kim"))  # fmt: skip
    marks.add_feedback(Feedback("right", "q2?", "a2", created_by="kim"))
    marks.decide_feedback(wrong.id, "resolved", decided_by="kim", note="fixed")


def _plain(value):
    if is_dataclass(value):
        return _plain(asdict(value))
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items() if k not in ("created_at", "rowid")}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    if isinstance(value, set):
        return sorted(_plain(v) for v in value)
    return value


def _reads(store: Store) -> dict:
    """A broad set of public reads, normalised for comparison."""
    out: dict = {}
    accounts = Accounts(store)
    out["users"] = _plain(accounts.list_users())
    out["by_email"] = _plain(accounts.by_email("KIM@example.com"))
    out["by_sso"] = _plain(accounts.by_sso("https://idp", "sub-1"))
    out["audit"] = _plain(accounts.list_audit(limit=100))
    out["audit_actions"] = accounts.audit_actions()
    out["projects"] = _plain(store.list_projects(include_archived=True))
    out["meta"] = store.get_meta("custom")
    out["schema"] = store.schema_version()
    for project in store.list_projects(include_archived=True):
        view = store.project(project.id)
        key = project.slug
        out[key, "sources"] = _plain(view.list_sources())
        out[key, "runs"] = _plain(view.list_runs())
        out[key, "snapshots"] = _plain(view.list_snapshots())
        out[key, "latest"] = _plain(view.latest_snapshot())
        out[key, "stamp"] = _plain(store.snapshot_stamp(project_id=project.id))
        out[key, "publish"] = store.get_publish_state(project_id=project.id)
        out[key, "members"] = _plain(accounts.list_members(project.id))
        out[key, "tokens"] = _plain(view.agent_tokens().list_tokens())
        out[key, "usage"] = _plain(view.agent_tokens().usage())
        out[key, "decisions"] = _plain(view.decisions().list())
        out[key, "grades"] = _plain(view.list_source_grades())
        for run in view.list_runs():
            out[key, "steps", run.id] = _plain(view.store.get_steps(run.id))
        for source in view.list_sources():
            out[key, "manifest", source.name] = view.store.get_file_manifest(source.id)
            out[key, "profile", source.name] = view.store.get_source_profile(source.id)
            out[key, "baseline", source.name] = view.store.get_semantic_baseline(source.id)
    docs = DocumentStore(store)
    aligns = AlignmentStore(store)
    for source in store.list_sources():
        out["docs", source.name] = _plain(docs.list_documents(source.id))
        out["chunks", source.name] = _plain(docs.chunks_for_source(source.id))
        out["concepts", source.name] = _plain(docs.list_concepts(source.id))
        out["relations", source.name] = _plain(docs.list_relations(source.id))
        out["evidence", source.name] = _plain(docs.evidence_rows(source.id))
        out["evstats", source.name] = docs.evidence_stats(source.id)
        out["aligns", source.name] = _plain(aligns.list(source.id))
        out["previews", source.name] = _plain(aligns.list(source.id, preview=True))
        out["ontology_identity", source.name] = docs.ontology_identity(source.id)
    out["embeddings"] = aligns.count_term_embeddings()
    out["aliases"] = aligns.alias_additions()
    out["refresh"] = aligns.pending_refreshes()
    ev = EvalStore(store)
    out["eval_items"] = _plain(ev.list_items())
    out["eval_runs"] = _plain(ev.list_runs())
    for run in ev.list_runs():
        out["eval_results", run["id"]] = _plain(ev.results(run["id"]))
    pg = PlaygroundStore(store)
    out["index_meta"] = _plain(pg.index_meta("s"))
    out["index_rows"] = _plain(pg.index_rows("s"))
    convs = pg.list_conversations("s")
    out["conversations"] = _plain(convs)
    for conv in convs:
        out["messages", conv["id"]] = _plain(pg.messages(conv["id"]))
    out["checks"] = _plain(CheckStore(store).list())
    out["proposals"] = _plain(AgentProposals(store).list())
    marks = Confirmations(store, store.default_project_id)
    out["confirmations"] = _plain(marks.all())
    out["experts"] = _plain(marks.experts())
    out["expert_threshold"] = marks.expert_threshold()
    out["feedback"] = _plain(marks.list_feedback())
    return out


def _sha(path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else ""


@pytest.fixture
def populated(tmp_path, monkeypatch):
    monkeypatch.setattr(acc, "PBKDF2_ROUNDS", 1000)
    store = Store(tmp_path / "ontology.db", default_project_slug="ops")
    _populate(store)
    return store


@pytest.fixture
def target():
    backend = make_pg_backend()
    try:
        yield backend
    finally:
        backend.drop_schema()
        backend.close()


def test_a_populated_store_reads_the_same_from_postgres(populated, target):
    before = {p: _sha(p) for p in (populated.path, populated.path.with_name("ontology.db-wal"))}
    reports = copy_store(populated.path, target)
    assert [r.table for r in reports] == list(PG_TABLE_ORDER)
    assert all(r.source_rows == r.target_rows and r.sample_ok for r in reports)
    counts = {r.table: r.source_rows for r in reports}
    assert counts == table_counts(populated.path)
    assert all(counts[t] > 0 for t in (
        "users", "sessions", "projects", "sources", "runs", "steps", "ontology_snapshots",
        "documents", "chunks", "concepts", "relations", "evidence", "alignments",
        "alignment_previews", "eval_items", "eval_runs", "eval_results", "audit_log",
        "agent_tokens", "agent_calls", "agent_proposals", "review_decisions", "memberships",
        "playground_conversations", "playground_messages", "playground_index",
        "playground_checks", "login_tokens", "sso_states", "term_embeddings",
        "term_alias_additions", "term_refresh_pending", "file_manifests", "source_profiles",
        "source_grades", "semantic_baselines", "store_meta", "schema_version",
        "confirmations", "area_experts", "answer_feedback",
    )), counts  # fmt: skip
    moved = Store(target_path(populated), backend=target)

    def dump(store):
        reads = {str(k): v for k, v in _reads(store).items()}
        return json.dumps(reads, sort_keys=True, default=str, ensure_ascii=False)

    assert dump(moved) == dump(populated)
    # the SQLite store was only read
    assert {p: _sha(p) for p in before} == before


def target_path(store):
    return store.path.with_name("unused.db")


def test_sequences_continue_after_the_copied_rows(populated, target):
    copy_store(populated.path, target)
    moved = Store(target_path(populated), backend=target)
    accounts = Accounts(moved)
    last_audit = accounts.list_audit(limit=1)[0]["id"]
    accounts.record("after")
    assert accounts.list_audit(limit=1)[0]["id"] == last_audit + 1
    # the rowid tie-break keeps insertion order across the copy
    ids_before = [r.id for r in moved.list_runs()]
    new = moved.create_run(kind="build", source_id=None)
    assert [r.id for r in moved.list_runs()] == [new.id, *ids_before]
    ev = EvalStore(moved)
    run = ev.start_run(1, 1)
    ev.record_result(run["id"], {"item_id": "i", "claim": "c", "expected": "e", "verdict": "v"})
    with moved._conn() as conn:
        seqs = [r[0] for r in conn.execute("SELECT seq FROM eval_results ORDER BY seq")]
    assert len(seqs) == 3 and seqs[-1] > seqs[-2] > seqs[-3]
    pg = PlaygroundStore(moved)
    conv = pg.create_conversation("s", "after")
    assert pg.list_conversations("s")[0]["id"] == conv
    assert pg.add_message(conv, "user", "x") > 3


def test_a_target_that_holds_data_is_refused(populated, target):
    copy_store(populated.path, target)
    with pytest.raises(MigrateError, match="already holds data"):
        copy_store(populated.path, target)
    moved = Store(target_path(populated), backend=target)
    assert len(moved.list_all_sources()) == 2  # untouched by the refused second run


def test_a_pristine_postgres_store_is_a_valid_target(tmp_path, target):
    empty = Store(tmp_path / "empty.db")
    Store(tmp_path / "unused.db", backend=target)  # the baseline (and its seed rows) exist
    copy_store(empty.path, target)
    moved = Store(tmp_path / "unused.db", backend=target)
    assert [p.slug for p in moved.list_projects()] == ["default"]
    assert moved.schema_version() == 27


def test_an_active_run_blocks_the_migration(populated, target):
    populated.create_run(kind="build", source_id=None)  # status running
    with pytest.raises(MigrateError, match="active"):
        copy_store(populated.path, target)
    with target.pool.connection() as raw:  # nothing was written
        assert raw.execute("SELECT to_regclass('schema_version')").fetchone()[0] is None


def test_a_failed_verification_leaves_the_target_untouched(populated, target, monkeypatch):
    from ontology.store import migrate

    real = migrate._all_rows_equal
    monkeypatch.setattr(
        migrate, "_all_rows_equal", lambda s, r, t, c: t != "chunks" and real(s, r, t, c)
    )
    with pytest.raises(MigrateError, match="chunks"):
        copy_store(populated.path, target)
    with target.pool.connection() as raw:
        assert raw.execute("SELECT count(*) FROM sources").fetchone()[0] == 0
        assert raw.execute("SELECT count(*) FROM users").fetchone()[0] == 0


def test_the_cli_migrates_and_refuses(populated, tmp_path, monkeypatch):
    schema = f"onto_store_test_{uuid.uuid4().hex[:10]}"
    home = populated.path.parent
    for key, value in {
        "ONTOLOGY_HOME": str(home), "ONTOLOGY_STORE_SCHEMA": schema, "POSTGRES_HOST": PG_HOST,
        "POSTGRES_PORT": str(PG_PORT), "POSTGRES_USER": "ontology", "POSTGRES_PASSWORD": "",
        "POSTGRES_DATABASE": "ontology",
    }.items():  # fmt: skip
        monkeypatch.setenv(key, value)
    try:
        res = runner.invoke(cli_app, ["store", "migrate", "--to", "postgres"])
        assert res.exit_code != 0  # needs --yes without a terminal
        res = runner.invoke(cli_app, ["store", "migrate", "--to", "postgres", "--yes"])
        assert res.exit_code == 0, res.output
        assert "users" in res.output and "chunks" in res.output and "OK" in res.output
        again = runner.invoke(cli_app, ["store", "migrate", "--to", "postgres", "--yes"])
        assert again.exit_code != 0 and "already holds data" in again.output
        backend = make_pg_backend(schema)
        moved = Store(tmp_path / "unused.db", backend=backend)
        assert [s.name for s in moved.list_sources()] == ["docs"]
        bad = runner.invoke(cli_app, ["store", "migrate", "--to", "mysql", "--yes"])
        assert bad.exit_code != 0
    finally:
        cleanup = make_pg_backend(schema)
        cleanup.drop_schema()
        cleanup.close()


def test_a_target_that_only_holds_what_shared_start_creates_is_empty(tmp_path, target):
    """Starting a node in shared mode creates ``secret:internal_key`` and the worker beat:
    migrating into that store is not refused."""
    empty = Store(tmp_path / "empty.db")
    node = Store(tmp_path / "unused.db", backend=target)
    node.shared_secret("internal_key")
    node.worker_beat()
    copy_store(empty.path, target)  # no MigrateError


def test_the_sqlite_installations_internal_key_becomes_the_shared_one(tmp_path, target):
    """Decision: the SQLite home's ``run/internal.key`` wins over the key the target made
    for itself, so engine/agent/CLI keys derived from it keep working after the move."""
    empty = Store(tmp_path / "empty.db")
    node = Store(tmp_path / "unused.db", backend=target)
    made = node.shared_secret("internal_key")
    old = "k" * 48
    copy_store(empty.path, target, internal_key=old)
    assert node.shared_secret("internal_key") == old != made


def test_the_targets_own_key_survives_when_the_sqlite_home_has_none(tmp_path, target):
    empty = Store(tmp_path / "empty.db")
    node = Store(tmp_path / "unused.db", backend=target)
    made = node.shared_secret("internal_key")
    copy_store(empty.path, target)
    assert node.shared_secret("internal_key") == made


# --- F15h: the whole table is verified, from one snapshot -----------------------------------


def test_a_difference_beyond_the_first_200_rows_is_caught(populated, target, monkeypatch):
    from ontology.store import migrate

    accounts = Accounts(populated)
    for i in range(300):
        accounts.record("bulk", detail={"i": i})

    def corrupt(raw, table):
        if table == "audit_log":  # row ~250 only: a sample of 200 never saw it
            raw.execute(
                "UPDATE audit_log SET action = 'tampered' WHERE id = "
                "(SELECT id FROM audit_log ORDER BY id OFFSET 250 LIMIT 1)"
            )

    monkeypatch.setattr(migrate, "_before_verify", corrupt)
    with pytest.raises(MigrateError, match="verification failed"):
        copy_store(populated.path, target)


def test_a_table_with_nullable_columns_verifies(populated, target):
    """The comparison does not depend on how either database orders NULLs or text."""
    reports = copy_store(populated.path, target)
    assert all(r.sample_ok for r in reports)


def test_pk_ignores_partial_and_expression_unique_indexes(tmp_path):
    import sqlite3

    from ontology.store.migrate import _pk

    conn = sqlite3.connect(tmp_path / "x.db")
    conn.execute("CREATE TABLE t (a TEXT, b TEXT, c TEXT)")
    conn.execute("CREATE UNIQUE INDEX p ON t (a) WHERE b IS NOT NULL")
    conn.execute("CREATE UNIQUE INDEX e ON t (lower(b))")
    assert _pk(conn, "t") == ["a", "b", "c"]  # neither identifies a row: every column
    conn.execute("CREATE UNIQUE INDEX good ON t (c, b)")
    assert _pk(conn, "t") == ["c", "b"]


def test_the_source_is_read_in_one_snapshot(populated, target, monkeypatch):
    """A writer that commits while the copy runs is not seen half-way."""
    import sqlite3

    from ontology.store import migrate

    def writer(raw, table):
        if table == PG_TABLE_ORDER[0]:
            w = sqlite3.connect(populated.path, timeout=1)
            w.execute("INSERT INTO audit_log (at, action) VALUES ('2026-01-01', 'late')")
            w.commit()
            w.close()

    monkeypatch.setattr(migrate, "_before_verify", writer)
    reports = copy_store(populated.path, target)
    assert all(r.source_rows == r.target_rows and r.sample_ok for r in reports)
