# SPDX-License-Identifier: MIT
"""Agent proposals (schema v17 table ``agent_proposals``), per project: a synonym, a
definition or a conflict an outside agent (a token with the ``propose`` or ``execute``
scope) suggests. A proposal waits for a person in the review inbox (item ``ag:<id>``);
nothing here changes the ontology, and a proposal is never evidence -- no tool reads these
rows as such, only their counts.

``fingerprint`` is the SHA-256 of the canonical kind, concept and payload: among the
*pending* proposals of a project it is unique, so the same suggestion is stored once.
``revision`` is the revision the agent was served when it proposed. ``note`` is the
deciding person's note; the agent's own is ``payload["agent_note"]`` (outside the
fingerprint).
"""

from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
from dataclasses import dataclass, field
from typing import Any

from ontology.store.backend import IntegrityError, savepoint
from ontology.store.db import Store, now_iso

KINDS: tuple[str, ...] = ("synonym", "definition", "conflict")
STATUSES: tuple[str, ...] = ("pending", "accepted", "rejected")


def fingerprint(kind: str, concept_id: str, payload: dict[str, Any]) -> str:
    """The dedupe key: SHA-256 over the canonical JSON of kind, concept and payload (the
    value compared case-insensitively, so ``Foo`` and ``foo`` are one suggestion)."""
    body = {
        k: (" ".join(v.split()).casefold() if isinstance(v, str) else v) for k, v in payload.items()
    }
    canon = json.dumps(
        {"kind": kind, "concept": concept_id, "payload": body},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canon.encode("utf-8")).hexdigest()


def _loads(text: str | None, default: Any) -> Any:
    try:
        return json.loads(text) if text else default
    except ValueError:
        return default


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


@dataclass
class Proposal:
    kind: str
    concept_id: str
    payload: dict[str, Any] = field(default_factory=dict)
    evidence: list[dict[str, Any]] = field(default_factory=list)
    token_id: str = ""
    requested_for: str = ""
    status: str = "pending"
    decided_by: str | None = None
    decided_at: str | None = None
    note: str = ""
    created_at: str = ""
    revision: int | None = None
    fingerprint: str = ""
    id: str = ""
    project_id: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "concept_id": self.concept_id,
            "payload": self.payload,
            "evidence": self.evidence,
            "token_id": self.token_id,
            "requested_for": self.requested_for,
            "status": self.status,
            "decided_by": self.decided_by,
            "decided_at": self.decided_at,
            "note": self.note,
            "created_at": self.created_at,
            "revision": self.revision,
            "fingerprint": self.fingerprint,
        }


def _proposal(row: sqlite3.Row) -> Proposal:
    return Proposal(
        id=row["id"],
        project_id=row["project_id"],
        kind=row["kind"],
        concept_id=row["concept_id"],
        payload=_loads(row["payload_json"], {}),
        evidence=_loads(row["evidence_json"], []),
        token_id=row["token_id"],
        requested_for=row["requested_for"],
        status=row["status"],
        decided_by=row["decided_by"],
        decided_at=row["decided_at"],
        note=row["note"],
        created_at=row["created_at"],
        revision=row["revision"],
        fingerprint=row["fingerprint"],
    )


class AgentProposals:
    """The agent proposals of one project (*project_id* None = the default project;
    prefer ``store.project(...).agent_proposals()``)."""

    def __init__(self, store: Store, project_id: str | None = None) -> None:
        self.store = store
        self.project_id = project_id or store.default_project_id

    def get(self, proposal_id: str) -> Proposal | None:
        with self.store._conn() as conn:
            row = conn.execute(
                "SELECT * FROM agent_proposals WHERE id = ? AND project_id = ?",
                (proposal_id, self.project_id),
            ).fetchone()
        return _proposal(row) if row else None

    def list(self, status: str | None = None, *, concept_id: str | None = None) -> list[Proposal]:
        sql, args = "SELECT * FROM agent_proposals WHERE project_id = ?", [self.project_id]
        if status is not None:
            sql += " AND status = ?"
            args.append(status)
        if concept_id is not None:
            sql += " AND concept_id = ?"
            args.append(concept_id)
        with self.store._conn() as conn:
            rows = conn.execute(sql + " ORDER BY created_at, id", args).fetchall()
        return [_proposal(r) for r in rows]

    def find_pending(self, fp: str) -> Proposal | None:
        with self.store._conn() as conn:
            row = conn.execute(
                "SELECT * FROM agent_proposals WHERE project_id = ? AND fingerprint = ? "
                "AND status = 'pending'",
                (self.project_id, fp),
            ).fetchone()
        return _proposal(row) if row else None

    def count_pending(self, token_id: str) -> int:
        with self.store._conn() as conn:
            return conn.execute(
                "SELECT count(*) FROM agent_proposals WHERE project_id = ? AND token_id = ? "
                "AND status = 'pending'",
                (self.project_id, token_id),
            ).fetchone()[0]

    def concept_counts(self, concept_id: str) -> dict[str, int]:
        """``{pending_proposals, open_conflicts}`` of one concept: proposals still waiting,
        and conflicts a person accepted (acknowledged as real)."""
        with self.store._conn() as conn:
            pending = conn.execute(
                "SELECT count(*) FROM agent_proposals WHERE project_id = ? AND concept_id = ? "
                "AND status = 'pending'",
                (self.project_id, concept_id),
            ).fetchone()[0]
            conflicts = conn.execute(
                "SELECT count(*) FROM agent_proposals WHERE project_id = ? AND concept_id = ? "
                "AND kind = 'conflict' AND status = 'accepted'",
                (self.project_id, concept_id),
            ).fetchone()[0]
        return {"pending_proposals": pending, "open_conflicts": conflicts}

    def add(self, proposal: Proposal, *, quota: int | None = None) -> tuple[Proposal, str]:
        """Store *proposal*: ``(row, outcome)`` with outcome ``created``, ``duplicate`` (an
        identical pending proposal exists: that one is returned), ``rejected`` (a person
        already rejected the same suggestion: nothing stored, *proposal* returned) or
        ``quota`` (the token already has *quota* pending ones: nothing stored, *proposal*
        returned). The checks and the insert are one immediate transaction, so the quota
        holds under concurrent calls."""
        pid = "prop_" + secrets.token_hex(6)
        with self.store._immediate() as conn:
            row = conn.execute(
                "SELECT * FROM agent_proposals WHERE project_id = ? AND fingerprint = ? "
                "AND status = 'pending'",
                (self.project_id, proposal.fingerprint),
            ).fetchone()
            if row is not None:
                return _proposal(row), "duplicate"
            if (
                conn.execute(
                    "SELECT 1 FROM agent_proposals WHERE project_id = ? AND fingerprint = ? "
                    "AND status = 'rejected' LIMIT 1",
                    (self.project_id, proposal.fingerprint),
                ).fetchone()
                is not None
            ):
                return proposal, "rejected"
            if quota is not None:
                held = conn.execute(
                    "SELECT count(*) FROM agent_proposals WHERE project_id = ? AND token_id = ? "
                    "AND status = 'pending'",
                    (self.project_id, proposal.token_id),
                ).fetchone()[0]
                if held >= quota:
                    return proposal, "quota"
            try:
                with savepoint(conn):  # Postgres aborts the transaction on the error
                    conn.execute(
                        "INSERT INTO agent_proposals (id, project_id, kind, concept_id, "
                        "payload_json, evidence_json, token_id, requested_for, status, note, "
                        "created_at, revision, fingerprint) "
                        "VALUES (?,?,?,?,?,?,?,?, 'pending', '', ?, ?, ?)",
                        (
                            pid,
                            self.project_id,
                            proposal.kind,
                            proposal.concept_id,
                            _dumps(proposal.payload),
                            _dumps(proposal.evidence),
                            proposal.token_id,
                            proposal.requested_for,
                            proposal.created_at or now_iso(),
                            proposal.revision,
                            proposal.fingerprint,
                        ),
                    )
            except IntegrityError:  # a concurrent identical proposal won
                row = conn.execute(
                    "SELECT * FROM agent_proposals WHERE project_id = ? AND fingerprint = ? "
                    "AND status = 'pending'",
                    (self.project_id, proposal.fingerprint),
                ).fetchone()
                if row is None:
                    raise
                return _proposal(row), "duplicate"
            row = conn.execute("SELECT * FROM agent_proposals WHERE id = ?", (pid,)).fetchone()
        return _proposal(row), "created"

    def decide(self, proposal_id: str, status: str, *, decided_by: str, note: str = "") -> bool:
        """Record a person's decision on a pending proposal (False: not pending)."""
        if status not in ("accepted", "rejected"):
            raise ValueError(f"a proposal is decided accepted or rejected, not {status!r}")
        with self.store._conn() as conn:
            cur = conn.execute(
                "UPDATE agent_proposals SET status = ?, decided_by = ?, decided_at = ?, note = ? "
                "WHERE id = ? AND project_id = ? AND status = 'pending'",
                (status, decided_by or "local", now_iso(), note, proposal_id, self.project_id),
            )
        return cur.rowcount > 0

    def reopen(self, proposal_id: str) -> bool:
        """Undo a decision: the proposal is pending again (False: it was pending, or an
        identical one is pending meanwhile)."""
        with self.store._conn() as conn:
            try:
                with savepoint(conn):
                    cur = conn.execute(
                        "UPDATE agent_proposals SET status = 'pending', decided_by = NULL, "
                        "decided_at = NULL, note = '' WHERE id = ? AND project_id = ? "
                        "AND status != 'pending'",
                        (proposal_id, self.project_id),
                    )
            except IntegrityError:
                return False
        return cur.rowcount > 0
