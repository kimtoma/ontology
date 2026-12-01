# SPDX-License-Identifier: MIT
"""Check questions (schema v16): answers of the playground a person marked as right, asked
again on a later revision to see whether the ontology still gives them.

A check is made from a stored turn of a conversation and keeps what can be compared
without a model:

* ``sparql`` -- the query and its result (columns and rows, as recorded: at most the
  recorder's row cap). It passes while the query returns the same columns and the same
  rows, in any order.
* ``chat`` -- the question and the concepts the accepted answer cited (evidence quotes and
  documents it cited are left out: their ids change with every build). It passes while
  retrieval for the question still finds every one of them: the model is not asked again,
  so a pass says the answer's sources are still there and still found, not that the
  wording would be the same.

Data questions (``sql``) are not checks: their answer depends on the rows of the source,
which change without the ontology changing.

A run records, per check, ``pass`` / ``fail`` / ``error``, the revision it ran on and what
differs. One check per ``(mode, question)`` in a project: marking the same question again
replaces what it expects.
"""

from __future__ import annotations

import json
import uuid
from typing import Any

from ontology.store.db import Store, now_iso

MODES: tuple[str, ...] = ("chat", "sparql")
MAX_CHECKS = 200
MAX_DIFF = 10
#: ids that mean the same thing in every revision (class and individual nodes)
STABLE_PREFIXES: tuple[str, ...] = ("concept-", "term-")


class CheckError(ValueError):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def expectation(messages: list[dict[str, Any]], message_id: int) -> tuple[str, str, dict[str, Any]]:
    """``(mode, question, expect)`` of the answer *message_id* among a conversation's
    *messages* (``PlaygroundStore.messages``); raises :class:`CheckError` when that turn
    cannot be a check."""
    at = next((i for i, m in enumerate(messages) if m["id"] == message_id), None)
    if at is None or messages[at]["role"] != "assistant" or at == 0:
        raise CheckError(404, "unknown_message", f"no answer {message_id} in this conversation")
    answer, asked = messages[at], messages[at - 1]
    question = str(asked.get("content") or "").strip()
    mode = answer.get("mode") or "chat"
    if asked["role"] != "user" or not question:
        raise CheckError(400, "not_checkable", "the answer has no question before it")
    if mode == "sparql":
        payload = answer.get("payload") or {}
        if payload.get("type") != "SELECT" or not isinstance(payload.get("rows"), list):
            raise CheckError(400, "not_checkable", "only SELECT results can be checked")
        if payload.get("truncated") or len(payload["rows"]) < int(payload.get("total") or 0):
            raise CheckError(
                400, "not_checkable", "the stored result is cut short: narrow the query first"
            )
        return (
            mode,
            question,
            {"columns": list(payload.get("columns") or []), "rows": payload["rows"]},
        )
    if mode == "chat":
        if answer.get("incomplete"):
            raise CheckError(400, "not_checkable", "the answer was cut short")
        cited = [
            {"id": str(c.get("id")), "label": str(c.get("label") or c.get("id"))}
            for c in (answer.get("citations") or {}).values()
            # concepts only: an evidence quote or a document gets a new id with every build
            if isinstance(c, dict) and str(c.get("id") or "").startswith(STABLE_PREFIXES)
        ]
        cited = list({c["id"]: c for c in cited}.values())
        if not cited:
            raise CheckError(
                400, "not_checkable", "the answer cites no concept: there is nothing to check"
            )
        return mode, question, {"cited": cited}
    raise CheckError(400, "not_checkable", "data questions are not checks: their rows change")


def _row_key(row: Any) -> str:
    return json.dumps(row, ensure_ascii=False, sort_keys=True, default=str)


def compare_sparql(expect: dict[str, Any], result: dict[str, Any]) -> dict[str, Any]:
    """``{status, ...}`` of a SELECT *result* against what the check expects."""
    if list(result.get("columns") or []) != list(expect.get("columns") or []):
        return {
            "status": "fail",
            "reason": "columns",
            "expected_columns": expect.get("columns") or [],
            "columns": result.get("columns") or [],
        }
    want = {_row_key(r): r for r in expect.get("rows") or []}
    have = {_row_key(r): r for r in result.get("rows") or []}
    missing = [want[k] for k in want if k not in have]
    added = [have[k] for k in have if k not in want]
    if not missing and not added and not result.get("truncated"):
        return {"status": "pass", "rows": len(have)}
    return {
        "status": "fail",
        "reason": "rows",
        "missing": missing[:MAX_DIFF],
        "added": added[:MAX_DIFF],
        "missing_count": len(missing),
        "added_count": len(added),
    }


def compare_chat(expect: dict[str, Any], found: set[str], known: set[str]) -> dict[str, Any]:
    """``{status, ...}``: every cited concept must be among the retrieved ids *found*;
    *known* (every element of the revision) tells a concept that is gone from one that is
    merely not found for the question any more."""
    cited = expect.get("cited") or []
    gone = [c for c in cited if c["id"] not in known]
    lost = [c for c in cited if c["id"] in known and c["id"] not in found]
    if not gone and not lost:
        return {"status": "pass", "cited": len(cited)}
    return {"status": "fail", "reason": "sources", "gone": gone, "not_found": lost}


class CheckStore:
    """The check questions of one project."""

    def __init__(self, store: Store, project_id: str | None = None) -> None:
        self.store = store
        self.project_id = project_id or store.default_project_id

    def _conn(self):
        return self.store._conn()

    @staticmethod
    def _row(r: Any) -> dict[str, Any]:
        return {
            "id": r["id"],
            "mode": r["mode"],
            "question": r["question"],
            "expect": json.loads(r["expect_json"]),
            "created_by": r["created_by"],
            "created_at": r["created_at"],
            "last": (
                {
                    "status": r["last_status"],
                    "revision": r["last_revision"],
                    "detail": json.loads(r["last_detail_json"]),
                    "run_at": r["last_run_at"],
                }
                if r["last_status"]
                else None
            ),
        }

    def list(self) -> list[dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM playground_checks WHERE project_id = ? ORDER BY created_at, id",
                (self.project_id,),
            ).fetchall()
        return [self._row(r) for r in rows]

    def put(self, mode: str, question: str, expect: dict[str, Any], created_by: str) -> dict:
        """Add the check, or replace what the same question expects (its last result is
        cleared: it was about the old expectation)."""
        if mode not in MODES:
            raise CheckError(400, "not_checkable", f"mode must be one of {', '.join(MODES)}")
        with self._conn() as conn:
            count = conn.execute(
                "SELECT COUNT(*) FROM playground_checks WHERE project_id = ? "
                "AND NOT (mode = ? AND question = ?)",
                (self.project_id, mode, question),
            ).fetchone()[0]
            if count >= MAX_CHECKS:
                raise CheckError(409, "too_many_checks", f"a project keeps {MAX_CHECKS} checks")
            conn.execute(
                "INSERT INTO playground_checks (id, project_id, mode, question, expect_json, "
                "created_by, created_at) VALUES (?,?,?,?,?,?,?) "
                "ON CONFLICT (project_id, mode, question) DO UPDATE SET "
                "expect_json = excluded.expect_json, created_by = excluded.created_by, "
                "created_at = excluded.created_at, last_status = NULL, last_revision = NULL, "
                "last_detail_json = '{}', last_run_at = NULL",
                (
                    uuid.uuid4().hex,
                    self.project_id,
                    mode,
                    question,
                    json.dumps(expect, ensure_ascii=False, default=str),
                    created_by,
                    now_iso(),
                ),
            )
            row = conn.execute(
                "SELECT * FROM playground_checks WHERE project_id = ? AND mode = ? "
                "AND question = ?",
                (self.project_id, mode, question),
            ).fetchone()
        return self._row(row)

    def delete(self, check_id: str) -> bool:
        with self._conn() as conn:
            cur = conn.execute(
                "DELETE FROM playground_checks WHERE id = ? AND project_id = ?",
                (check_id, self.project_id),
            )
        return cur.rowcount > 0

    def record(self, check_id: str, revision: int, result: dict[str, Any]) -> None:
        detail = {k: v for k, v in result.items() if k != "status"}
        with self._conn() as conn:
            conn.execute(
                "UPDATE playground_checks SET last_status = ?, last_revision = ?, "
                "last_detail_json = ?, last_run_at = ? WHERE id = ? AND project_id = ?",
                (
                    result["status"],
                    revision,
                    json.dumps(detail, ensure_ascii=False, default=str),
                    now_iso(),
                    check_id,
                    self.project_id,
                ),
            )
