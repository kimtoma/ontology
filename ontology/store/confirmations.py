# SPDX-License-Identifier: MIT
"""What people confirmed (schema v27), per project.

``confirmations`` is append-only: one row each time a person confirms a concept, a Term or
a relation (``action = confirm``) or takes a confirmation back (``revoke``). Nothing is
updated or deleted, so the history of a subject is its rows in ``id`` order and its current
state is the last one.

* ``subject_kind`` / ``subject_key`` -- ``concept`` and ``term`` carry the model local
  (``concept-<id>``, ``term-<id>``), ``relation`` the relation id of the concept API.
* ``origin`` -- ``explicit`` (the Confirm action), ``decision`` (a review decision that
  confirms: an accepted alignment, an acknowledged concept, an accepted definition),
  ``backfill`` (a decision made before v27, copied in once per project) or ``feedback``
  (only with ``revoke``: a reviewer found the evidence wrong while closing answer feedback,
  which takes back whatever confirmation stands, of either origin).

A subject is confirmed on two independent tracks (:func:`tracks`): the explicit one (the
``explicit`` rows) and the decision one (``decision`` and ``backfill`` rows). A row of one
track never changes the other; only a ``feedback`` revoke ends both.
* ``fingerprint`` -- a hash of the content the confirmation rests on when it was made
  (:func:`ontology.ontology.verified.fingerprint`); empty when unknown. A different
  fingerprint later means the content changed: the confirmation needs another look.
* ``area`` -- the source the subject comes from (what a person is an expert *in*).
* ``agent_assisted`` -- the person accepted an agent's proposal.

``area_experts``: the people an owner designated as expert of a source.
``answer_feedback``: a reader's verdict on a Workbench answer; ``wrong`` waits in the review
inbox (``fb:<id>``) with the evidence the reader picked, ``right`` is only kept as a signal.

The tables carry no foreign key to ``projects`` on purpose: a service rolled back to a
release before v27 can still delete a project.
"""

from __future__ import annotations

import json
import secrets
import sqlite3
from dataclasses import dataclass, field
from typing import Any

from ontology.store.db import Store, now_iso

SUBJECT_KINDS: tuple[str, ...] = ("concept", "term", "relation")
ACTIONS: tuple[str, ...] = ("confirm", "revoke")
ORIGINS: tuple[str, ...] = ("explicit", "decision", "backfill", "feedback")
#: how many answer verdicts one person may send in :data:`FEEDBACK_WINDOW_S`
FEEDBACK_LIMIT = 30
FEEDBACK_WINDOW_S = 3600
VERDICTS: tuple[str, ...] = ("right", "wrong")
FEEDBACK_STATUSES: tuple[str, ...] = ("pending", "resolved", "dismissed", "noted")
#: how many standing confirmations in one area make a person eligible to be its expert
DEFAULT_EXPERT_THRESHOLD = 20
_THRESHOLD_KEY = "expert_threshold:{project}"
_BACKFILL_KEY = "confirmations_backfill:{project}"


@dataclass
class Confirmation:
    subject_kind: str
    subject_key: str
    action: str = "confirm"
    origin: str = "explicit"
    actor: str = "local"
    user_id: str | None = None
    at: str = ""
    revision: int | None = None
    fingerprint: str = ""
    area: str = ""
    label: str = ""
    agent_assisted: bool = False
    note: str = ""
    id: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "subject_kind": self.subject_kind,
            "subject_key": self.subject_key,
            "action": self.action,
            "origin": self.origin,
            "by": self.actor,
            "at": self.at,
            "revision": self.revision,
            "area": self.area,
            "label": self.label,
            "agent_assisted": self.agent_assisted,
            "note": self.note,
        }


def _confirmation(row: sqlite3.Row) -> Confirmation:
    return Confirmation(
        id=row["id"],
        subject_kind=row["subject_kind"],
        subject_key=row["subject_key"],
        action=row["action"],
        origin=row["origin"],
        actor=row["actor"],
        user_id=row["user_id"],
        at=row["at"],
        revision=row["revision"],
        fingerprint=row["fingerprint"],
        area=row["area"],
        label=row["label"],
        agent_assisted=bool(row["agent_assisted"]),
        note=row["note"],
    )


@dataclass
class Track:
    """Where one subject stands, read from its rows (oldest first)."""

    #: the last row of the explicit track (a confirm or a revoke), or None
    explicit: Confirmation | None = None
    #: the confirm row of the review decision in force (None after its revoke)
    decision: Confirmation | None = None
    #: the last ``feedback`` revoke: everything confirmed before it is taken back
    withdrawn: Confirmation | None = None
    #: the newest row of any track
    last: Confirmation | None = None

    @property
    def explicit_confirm(self) -> Confirmation | None:
        """The explicit confirmation that stands (not revoked, not withdrawn since)."""
        row = self.explicit
        if row is None or row.action != "confirm":
            return None
        if self.withdrawn is not None and (self.withdrawn.id or 0) > (row.id or 0):
            return None
        return row

    @property
    def decision_confirm(self) -> Confirmation | None:
        """The decision's confirm row, unless a feedback revoke came after it."""
        row = self.decision
        if row is None:
            return None
        if self.withdrawn is not None and (self.withdrawn.id or 0) > (row.id or 0):
            return None
        return row


def tracks(rows: Any) -> dict[tuple[str, str], Track]:
    """``{(kind, key): Track}`` of history *rows* (oldest first)."""
    out: dict[tuple[str, str], Track] = {}
    for row in rows:
        track = out.setdefault((row.subject_kind, row.subject_key), Track())
        track.last = row
        if row.origin == "feedback":
            if row.action == "revoke":
                track.withdrawn = row
        elif row.origin == "explicit":
            track.explicit = row
        else:  # decision, backfill
            track.decision = row if row.action == "confirm" else None
    return out


@dataclass
class Feedback:
    verdict: str
    question: str = ""
    answer: str = ""
    conversation_id: str = ""
    message_id: str = ""
    evidence: list[dict[str, Any]] = field(default_factory=list)
    note: str = ""
    created_by: str = "local"
    user_id: str | None = None
    created_at: str = ""
    revision: int | None = None
    status: str = "pending"
    decided_by: str | None = None
    decided_at: str | None = None
    decision_note: str = ""
    id: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "verdict": self.verdict,
            "question": self.question,
            "answer": self.answer,
            "conversation_id": self.conversation_id,
            "message_id": self.message_id,
            "evidence": self.evidence,
            "note": self.note,
            "created_by": self.created_by,
            "created_at": self.created_at,
            "revision": self.revision,
            "status": self.status,
            "decided_by": self.decided_by,
            "decided_at": self.decided_at,
            "decision_note": self.decision_note,
        }


def _feedback(row: sqlite3.Row) -> Feedback:
    try:
        evidence = json.loads(row["evidence_json"] or "[]")
    except ValueError:
        evidence = []
    return Feedback(
        id=row["id"],
        verdict=row["verdict"],
        question=row["question"],
        answer=row["answer"],
        conversation_id=row["conversation_id"],
        message_id=row["message_id"],
        evidence=evidence if isinstance(evidence, list) else [],
        note=row["note"],
        created_by=row["created_by"],
        user_id=row["user_id"],
        created_at=row["created_at"],
        revision=row["revision"],
        status=row["status"],
        decided_by=row["decided_by"],
        decided_at=row["decided_at"],
        decision_note=row["decision_note"],
    )


class Confirmations:
    """The confirmations, experts and answer feedback of one project (*project_id* None =
    the default project; prefer ``store.project(...).confirmations()``)."""

    def __init__(self, store: Store, project_id: str | None = None) -> None:
        self.store = store
        self.project_id = project_id or store.default_project_id

    # --- history ----------------------------------------------------------------------

    def record(self, row: Confirmation) -> Confirmation:
        """Append *row* (never replaces anything)."""
        if row.subject_kind not in SUBJECT_KINDS:
            raise ValueError(f"unknown subject kind {row.subject_kind!r}")
        if row.action not in ACTIONS:
            raise ValueError(f"unknown action {row.action!r}")
        if row.origin not in ORIGINS:
            raise ValueError(f"unknown origin {row.origin!r}")
        if not row.subject_key:
            raise ValueError("a confirmation needs a subject")
        with self.store._conn() as conn:
            conn.execute(
                "INSERT INTO confirmations (project_id, subject_kind, subject_key, action, "
                "origin, actor, user_id, at, revision, fingerprint, area, label, "
                "agent_assisted, note) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    self.project_id,
                    row.subject_kind,
                    row.subject_key,
                    row.action,
                    row.origin,
                    row.actor or "local",
                    row.user_id,
                    row.at or now_iso(),
                    row.revision,
                    row.fingerprint or "",
                    row.area or "",
                    (row.label or "")[:300],
                    1 if row.agent_assisted else 0,
                    (row.note or "")[:1000],
                ),
            )
            saved = conn.execute(
                "SELECT * FROM confirmations WHERE project_id = ? AND subject_kind = ? "
                "AND subject_key = ? ORDER BY id DESC LIMIT 1",
                (self.project_id, row.subject_kind, row.subject_key),
            ).fetchone()
        return _confirmation(saved)

    def history(self, subject_kind: str, subject_key: str) -> list[Confirmation]:
        """Every row about one subject, oldest first."""
        with self.store._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM confirmations WHERE project_id = ? AND subject_kind = ? "
                "AND subject_key = ? ORDER BY id",
                (self.project_id, subject_kind, subject_key),
            ).fetchall()
        return [_confirmation(r) for r in rows]

    def all(self) -> list[Confirmation]:
        """Every row of the project, oldest first."""
        with self.store._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM confirmations WHERE project_id = ? ORDER BY id",
                (self.project_id,),
            ).fetchall()
        return [_confirmation(r) for r in rows]

    def latest(self) -> dict[tuple[str, str], Confirmation]:
        """The last row of every subject: ``{(kind, key): row}``."""
        out: dict[tuple[str, str], Confirmation] = {}
        for row in self.all():
            out[(row.subject_kind, row.subject_key)] = row
        return out

    def latest_of(self, subject_kind: str, subject_key: str) -> Confirmation | None:
        with self.store._conn() as conn:
            row = conn.execute(
                "SELECT * FROM confirmations WHERE project_id = ? AND subject_kind = ? "
                "AND subject_key = ? ORDER BY id DESC LIMIT 1",
                (self.project_id, subject_kind, subject_key),
            ).fetchone()
        return _confirmation(row) if row else None

    # --- the one-time copy of decisions made before v27 --------------------------------

    def tracks(self) -> dict[tuple[str, str], Track]:
        """:func:`tracks` of the project's history."""
        return tracks(self.all())

    def backfilled(self) -> bool:
        return self.store.get_meta(_BACKFILL_KEY.format(project=self.project_id)) is not None

    def mark_backfilled(self) -> None:
        self.store.set_meta(_BACKFILL_KEY.format(project=self.project_id), now_iso())

    def backfill_rows(self, rows: list[Confirmation]) -> int:
        """Write the one-time copy *rows* (``origin = backfill``) and the done marker in
        one write transaction, at most once per project: a second caller (another thread,
        process or node) finds the marker and writes nothing. A subject that already has a
        concept row is skipped. Returns the rows written."""
        key = _BACKFILL_KEY.format(project=self.project_id)
        written = 0
        with self.store._immediate() as conn:
            if conn.execute("SELECT 1 FROM store_meta WHERE key = ?", (key,)).fetchone():
                return 0
            have = {
                r["subject_key"]
                for r in conn.execute(
                    "SELECT DISTINCT subject_key FROM confirmations "
                    "WHERE project_id = ? AND subject_kind = 'concept'",
                    (self.project_id,),
                ).fetchall()
            }
            for row in rows:
                if row.subject_kind != "concept" or row.subject_key in have:
                    continue
                have.add(row.subject_key)
                conn.execute(
                    "INSERT INTO confirmations (project_id, subject_kind, subject_key, action, "
                    "origin, actor, user_id, at, revision, fingerprint, area, label, "
                    "agent_assisted, note) VALUES (?,?,?,'confirm','backfill',?,?,?,?,'',?,?,?,'')",
                    (
                        self.project_id,
                        row.subject_kind,
                        row.subject_key,
                        row.actor or "local",
                        row.user_id,
                        row.at or now_iso(),
                        row.revision,
                        row.area or "",
                        (row.label or "")[:300],
                        1 if row.agent_assisted else 0,
                    ),
                )
                written += 1
            conn.execute("INSERT INTO store_meta (key, value) VALUES (?, ?)", (key, now_iso()))
        return written

    # --- experts ----------------------------------------------------------------------

    def expert_threshold(self) -> int:
        raw = self.store.get_meta(_THRESHOLD_KEY.format(project=self.project_id))
        try:
            value = int(raw) if raw is not None else DEFAULT_EXPERT_THRESHOLD
        except ValueError:
            return DEFAULT_EXPERT_THRESHOLD
        return value if value >= 1 else DEFAULT_EXPERT_THRESHOLD

    def set_expert_threshold(self, value: int) -> int:
        if not 1 <= int(value) <= 10000:
            raise ValueError("the expert threshold is a number from 1 to 10000")
        self.store.set_meta(_THRESHOLD_KEY.format(project=self.project_id), str(int(value)))
        return int(value)

    def experts(self) -> list[dict[str, str]]:
        """``[{area, actor, designated_by, designated_at}]``, by area then actor."""
        with self.store._conn() as conn:
            rows = conn.execute(
                "SELECT area, actor, designated_by, designated_at FROM area_experts "
                "WHERE project_id = ? ORDER BY area, actor",
                (self.project_id,),
            ).fetchall()
        return [
            {
                "area": r["area"],
                "actor": r["actor"],
                "designated_by": r["designated_by"],
                "designated_at": r["designated_at"],
            }
            for r in rows
        ]

    def expert_pairs(self) -> frozenset[tuple[str, str]]:
        """``{(area, actor)}`` of the designated experts."""
        return frozenset((e["area"], e["actor"]) for e in self.experts())

    def designate(self, area: str, actor: str, *, by: str) -> bool:
        """Make *actor* the expert of *area* (False: already is)."""
        if not area or not actor:
            raise ValueError("an expert needs an area and a person")
        with self.store._conn() as conn:
            have = conn.execute(
                "SELECT 1 FROM area_experts WHERE project_id = ? AND area = ? AND actor = ?",
                (self.project_id, area, actor),
            ).fetchone()
            if have is not None:
                return False
            conn.execute(
                "INSERT INTO area_experts (project_id, area, actor, designated_by, "
                "designated_at) VALUES (?,?,?,?,?)",
                (self.project_id, area, actor, by or "local", now_iso()),
            )
        return True

    def undesignate(self, area: str, actor: str) -> bool:
        with self.store._conn() as conn:
            cur = conn.execute(
                "DELETE FROM area_experts WHERE project_id = ? AND area = ? AND actor = ?",
                (self.project_id, area, actor),
            )
        return cur.rowcount > 0

    # --- answer feedback --------------------------------------------------------------

    def add_feedback(self, fb: Feedback) -> Feedback:
        if fb.verdict not in VERDICTS:
            raise ValueError(f"feedback is right or wrong, not {fb.verdict!r}")
        fid = "fb_" + secrets.token_hex(6)
        status = "pending" if fb.verdict == "wrong" else "noted"
        with self.store._conn() as conn:
            conn.execute(
                "INSERT INTO answer_feedback (id, project_id, verdict, question, answer, "
                "conversation_id, message_id, evidence_json, note, created_by, user_id, "
                "created_at, revision, status, decision_note) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?, '')",
                (
                    fid,
                    self.project_id,
                    fb.verdict,
                    fb.question[:2000],
                    fb.answer[:8000],
                    fb.conversation_id[:200],
                    fb.message_id[:200],
                    json.dumps(fb.evidence, ensure_ascii=False, default=str),
                    fb.note[:1000],
                    fb.created_by or "local",
                    fb.user_id,
                    fb.created_at or now_iso(),
                    fb.revision,
                    status,
                ),
            )
            row = conn.execute("SELECT * FROM answer_feedback WHERE id = ?", (fid,)).fetchone()
        return _feedback(row)

    def find_feedback(
        self, *, created_by: str, user_id: str | None, conversation_id: str, message_id: str
    ) -> Feedback | None:
        """The verdict this person already sent on that answer (the newest), or None."""
        sql = (
            "SELECT * FROM answer_feedback WHERE project_id = ? AND conversation_id = ? "
            "AND message_id = ? AND "
        )
        args: list[Any] = [self.project_id, conversation_id, message_id]
        if user_id is not None:
            sql += "user_id = ?"
            args.append(user_id)
        else:
            sql += "user_id IS NULL AND created_by = ?"
            args.append(created_by or "local")
        with self.store._conn() as conn:
            row = conn.execute(sql + " ORDER BY created_at DESC, id DESC LIMIT 1", args).fetchone()
        return _feedback(row) if row else None

    def count_feedback_since(self, *, created_by: str, user_id: str | None, since: str) -> int:
        """How many verdicts this person sent at or after *since* (an ISO time)."""
        sql = "SELECT count(*) FROM answer_feedback WHERE project_id = ? AND created_at >= ? AND "
        args: list[Any] = [self.project_id, since]
        if user_id is not None:
            sql += "user_id = ?"
            args.append(user_id)
        else:
            sql += "user_id IS NULL AND created_by = ?"
            args.append(created_by or "local")
        with self.store._conn() as conn:
            row = conn.execute(sql, args).fetchone()
        return int(row[0] or 0)

    def get_feedback(self, feedback_id: str) -> Feedback | None:
        with self.store._conn() as conn:
            row = conn.execute(
                "SELECT * FROM answer_feedback WHERE id = ? AND project_id = ?",
                (feedback_id, self.project_id),
            ).fetchone()
        return _feedback(row) if row else None

    def list_feedback(self, verdict: str | None = None) -> list[Feedback]:
        sql, args = "SELECT * FROM answer_feedback WHERE project_id = ?", [self.project_id]
        if verdict is not None:
            sql += " AND verdict = ?"
            args.append(verdict)
        with self.store._conn() as conn:
            rows = conn.execute(sql + " ORDER BY created_at, id", args).fetchall()
        return [_feedback(r) for r in rows]

    def decide_feedback(self, feedback_id: str, status: str, *, decided_by: str, note: str) -> bool:
        """Close a pending ``wrong`` feedback (False: not pending)."""
        if status not in ("resolved", "dismissed"):
            raise ValueError("feedback is closed as resolved or dismissed")
        with self.store._conn() as conn:
            cur = conn.execute(
                "UPDATE answer_feedback SET status = ?, decided_by = ?, decided_at = ?, "
                "decision_note = ? WHERE id = ? AND project_id = ? AND status = 'pending'",
                (
                    status,
                    decided_by or "local",
                    now_iso(),
                    note[:1000],
                    feedback_id,
                    self.project_id,
                ),
            )
        return cur.rowcount > 0

    def reopen_feedback(self, feedback_id: str) -> bool:
        with self.store._conn() as conn:
            cur = conn.execute(
                "UPDATE answer_feedback SET status = 'pending', decided_by = NULL, "
                "decided_at = NULL, decision_note = '' WHERE id = ? AND project_id = ? "
                "AND status IN ('resolved', 'dismissed')",
                (feedback_id, self.project_id),
            )
        return cur.rowcount > 0
