# SPDX-License-Identifier: MIT
"""The evaluation set of a project and its batch runs (schema v18: ``eval_items``,
``eval_runs``, ``eval_results``), per project.

An item is a labelled claim (``expected`` is supported, contradicted or not_found); a run
is the claim check over every item at one revision, with per-claim results and the metrics
of :func:`ontology.ontology.evaluation.score`. A result keeps a copy of the claim text, so
deleting an item leaves old runs readable. At most one run per project is ``running``
(enforced here, in one immediate transaction). A ``running`` row whose job is gone (the
service restarted) is closed as failed by :meth:`EvalStore.sweep`.
"""

from __future__ import annotations

import json
import secrets
import sqlite3
from typing import Any

from ontology.store.db import Store, now_iso
from ontology.store.shared import DB_NOW_ISO

STATUSES = ("running", "succeeded", "failed", "cancelled")
#: At most this many items per project: a run makes one sequential model call per item.
MAX_ITEMS = 500


def new_run_id() -> str:
    return "evr_" + secrets.token_hex(6)


class DuplicateClaim(Exception):
    """The project already has an item with this claim."""


class SetFull(Exception):
    """The project's evaluation set already has :data:`MAX_ITEMS` items."""


class RunInProgress(Exception):
    """The project already has a running run."""

    def __init__(self, run_id: str) -> None:
        super().__init__(run_id)
        self.run_id = run_id


def _loads(text: str | None, default: Any) -> Any:
    try:
        return json.loads(text) if text else default
    except ValueError:
        return default


def _item(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "claim": row["claim"],
        "expected": row["expected"],
        "note": row["note"],
        "created_by": row["created_by"],
        "created_at": row["created_at"],
    }


def _run(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "revision": row["revision"],
        "status": row["status"],
        "started_by": row["started_by"],
        "started_at": row["started_at"],
        "finished_at": row["finished_at"],
        "error": row["error"],
        "metrics": _loads(row["metrics_json"], {}),
        "done": row["done"],
        "total": row["total"],
    }


def _result(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "item_id": row["item_id"],
        "claim": row["claim"],
        "expected": row["expected"],
        "verdict": row["verdict"],
        "reason": row["reason"],
        "citations": _loads(row["citations_json"], []),
        "fabricated": row["fabricated"],
        "ms": row["ms"],
    }


class EvalStore:
    """The evaluation items and runs of one project (*project_id* None = the default
    project; prefer ``store.project(...).evaluation()``)."""

    def __init__(self, store: Store, project_id: str | None = None) -> None:
        self.store = store
        self.project_id = project_id or store.default_project_id

    # --- items ------------------------------------------------------------------------

    def list_items(self) -> list[dict[str, Any]]:
        with self.store._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM eval_items WHERE project_id = ? ORDER BY created_at, id",
                (self.project_id,),
            ).fetchall()
        return [_item(r) for r in rows]

    def add_item(
        self, claim: str, expected: str, note: str = "", created_by: str = ""
    ) -> dict[str, Any]:
        """Store one item; :class:`DuplicateClaim` when the claim is already there,
        :class:`SetFull` when the set is at :data:`MAX_ITEMS`."""
        made = self.import_items([{"claim": claim, "expected": expected, "note": note}], created_by)
        if made["overflow"]:
            raise SetFull(MAX_ITEMS)
        if not made["added"]:
            raise DuplicateClaim(claim)
        return made["items"][0]

    def import_items(self, items: list[dict[str, str]], created_by: str = "") -> dict[str, Any]:
        """Store the (already cleaned) *items*, skipping claims already present (also
        repeated inside *items*): ``{"added", "skipped", "overflow", "items"}`` (the stored
        ones). A new claim that would take the set past :data:`MAX_ITEMS` is not stored;
        ``overflow`` lists its positions in *items*."""
        stored: list[dict[str, Any]] = []
        overflow: list[int] = []
        skipped = 0
        with self.store._immediate() as conn:
            size = conn.execute(
                "SELECT count(*) FROM eval_items WHERE project_id = ?", (self.project_id,)
            ).fetchone()[0]
            for pos, it in enumerate(items):
                if (
                    size + len(stored) >= MAX_ITEMS
                    and not conn.execute(
                        "SELECT 1 FROM eval_items WHERE project_id = ? AND claim = ?",
                        (self.project_id, it["claim"]),
                    ).fetchone()
                ):
                    overflow.append(pos)
                    continue
                item_id = "evi_" + secrets.token_hex(6)
                created = now_iso()
                cur = conn.execute(
                    "INSERT INTO eval_items (id, project_id, claim, expected, note, "
                    "created_by, created_at) VALUES (?, ?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT DO NOTHING",
                    (
                        item_id,
                        self.project_id,
                        it["claim"],
                        it["expected"],
                        it.get("note", ""),
                        created_by,
                        created,
                    ),
                )
                if cur.rowcount:
                    stored.append(
                        {
                            "id": item_id,
                            "claim": it["claim"],
                            "expected": it["expected"],
                            "note": it.get("note", ""),
                            "created_by": created_by,
                            "created_at": created,
                        }
                    )
                else:
                    skipped += 1
        return {"added": len(stored), "skipped": skipped, "overflow": overflow, "items": stored}

    def delete_item(self, item_id: str) -> bool:
        with self.store._conn() as conn:
            cur = conn.execute(
                "DELETE FROM eval_items WHERE id = ? AND project_id = ?",
                (item_id, self.project_id),
            )
        return cur.rowcount > 0

    # --- runs -------------------------------------------------------------------------

    def sweep(self, live: set[str] | frozenset[str] = frozenset()) -> int:
        """Close every ``running`` run of the project that is not in *live* (the ids a
        job of this process still works on) as failed: ``interrupted``. With the shared
        store (several processes) *live* means nothing: a run is closed only when its owner
        stopped heartbeating for :data:`~ontology.store.shared.RUN_HEARTBEAT_TTL_S` by the
        database clock, so another process's live run is never failed."""
        if self.store.shared:
            return self._sweep_by_heartbeat()
        with self.store._immediate() as conn:
            rows = conn.execute(
                "SELECT id FROM eval_runs WHERE project_id = ? AND status = 'running'",
                (self.project_id,),
            ).fetchall()
            dead = [r["id"] for r in rows if r["id"] not in live]
            for rid in dead:
                conn.execute(
                    "UPDATE eval_runs SET status = 'failed', finished_at = ?, error = ? "
                    "WHERE id = ?",
                    (now_iso(), "interrupted", rid),
                )
        return len(dead)

    def _sweep_by_heartbeat(self) -> int:
        from ontology.store.shared import DB_NOW_ISO, HEARTBEAT_AGE, RUN_HEARTBEAT_TTL_S

        with self.store._conn() as conn:
            return int(
                conn.execute(
                    f"UPDATE eval_runs SET status = 'failed', finished_at = {DB_NOW_ISO}, "
                    "error = 'interrupted' WHERE project_id = ? AND status = 'running' "
                    f"AND {HEARTBEAT_AGE} > ?",
                    (self.project_id, RUN_HEARTBEAT_TTL_S),
                ).rowcount
            )

    def request_cancel(self, run_id: str) -> bool:
        """Ask the process that works on the running run to stop it (shared mode: it may be
        another process); False when the run is not running."""
        with self.store._conn() as conn:
            return bool(
                conn.execute(
                    "UPDATE eval_runs SET cancel_requested = 1 "
                    "WHERE id = ? AND project_id = ? AND status = 'running'",
                    (run_id, self.project_id),
                ).rowcount
            )

    def cancel_requested(self, run_id: str) -> bool:
        with self.store._conn() as conn:
            row = conn.execute(
                "SELECT cancel_requested FROM eval_runs WHERE id = ? AND project_id = ?",
                (run_id, self.project_id),
            ).fetchone()
        return bool(row and row[0])

    def start_run(
        self, revision: int, total: int, started_by: str = "", run_id: str | None = None
    ) -> dict[str, Any]:
        """A new ``running`` run (with the id from :func:`new_run_id` when the caller
        registered it first); :class:`RunInProgress` when one is already running."""
        run_id = run_id or new_run_id()
        with self.store._immediate() as conn:
            busy = conn.execute(
                "SELECT id FROM eval_runs WHERE project_id = ? AND status = 'running'",
                (self.project_id,),
            ).fetchone()
            if busy is not None:
                raise RunInProgress(busy["id"])
            shared = self.store.shared
            conn.execute(
                "INSERT INTO eval_runs (id, project_id, revision, status, started_by, "
                "started_at, total" + (", owner, heartbeat_at" if shared else "") + ") "
                "VALUES (?, ?, ?, 'running', ?, ?, ?"
                + (f", ?, {DB_NOW_ISO}" if shared else "")
                + ")",
                (
                    run_id,
                    self.project_id,
                    revision,
                    started_by,
                    now_iso(),
                    total,
                    *((self.store.owner_id,) if shared else ()),
                ),
            )
        run = self.get_run(run_id)
        assert run is not None
        return run

    def record_result(self, run_id: str, result: dict[str, Any]) -> None:
        """Store one result and advance the run's ``done`` counter (one transaction)."""
        with self.store._immediate() as conn:
            # a replaced result gets a new ``seq`` (as INSERT OR REPLACE did): delete, insert
            conn.execute(
                "DELETE FROM eval_results WHERE run_id = ? AND item_id = ?",
                (run_id, result["item_id"]),
            )
            conn.execute(
                "INSERT INTO eval_results (run_id, item_id, claim, expected, verdict, "
                "reason, citations_json, fabricated, ms) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    run_id,
                    result["item_id"],
                    result["claim"],
                    result["expected"],
                    result["verdict"],
                    result.get("reason") or "",
                    json.dumps(result.get("citations") or [], ensure_ascii=False),
                    int(result.get("fabricated") or 0),
                    int(result.get("ms") or 0),
                ),
            )
            conn.execute(
                "UPDATE eval_runs SET done = (SELECT count(*) FROM eval_results WHERE run_id = ?) "
                "WHERE id = ? AND project_id = ?",
                (run_id, run_id, self.project_id),
            )

    def finish_run(
        self,
        run_id: str,
        status: str,
        *,
        metrics: dict[str, Any] | None = None,
        error: str | None = None,
    ) -> bool:
        """Close a ``running`` run as *status* (False when it was not running any more)."""
        if status not in STATUSES or status == "running":
            raise ValueError(f"bad final status {status!r}")
        shared = self.store.shared
        with self.store._immediate() as conn:
            # shared mode: only the run's own owner writes its end (a run reaped, or taken
            # over by another process, is not overwritten as succeeded by its zombie)
            cur = conn.execute(
                "UPDATE eval_runs SET status = ?, finished_at = ?, error = ?, "
                "metrics_json = ? WHERE id = ? AND project_id = ? AND status = 'running'"
                + (" AND owner = ?" if shared else ""),
                (
                    status,
                    now_iso(),
                    error,
                    json.dumps(metrics or {}, ensure_ascii=False),
                    run_id,
                    self.project_id,
                    *((self.store.owner_id,) if shared else ()),
                ),
            )
        return cur.rowcount > 0

    def list_runs(self, limit: int = 20) -> list[dict[str, Any]]:
        with self.store._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM eval_runs WHERE project_id = ? "
                "ORDER BY started_at DESC, id DESC LIMIT ?",
                (self.project_id, limit),
            ).fetchall()
        return [_run(r) for r in rows]

    def get_run(self, run_id: str) -> dict[str, Any] | None:
        with self.store._conn() as conn:
            row = conn.execute(
                "SELECT * FROM eval_runs WHERE id = ? AND project_id = ?",
                (run_id, self.project_id),
            ).fetchone()
        return _run(row) if row else None

    def running(self) -> dict[str, Any] | None:
        with self.store._conn() as conn:
            row = conn.execute(
                "SELECT * FROM eval_runs WHERE project_id = ? AND status = 'running'",
                (self.project_id,),
            ).fetchone()
        return _run(row) if row else None

    def latest_run(self, revision: int, status: str) -> dict[str, Any] | None:
        """The project's newest run of *revision* with *status* (``succeeded``/``running``)."""
        with self.store._conn() as conn:
            row = conn.execute(
                "SELECT * FROM eval_runs WHERE project_id = ? AND revision = ? AND status = ? "
                "ORDER BY started_at DESC, id DESC LIMIT 1",
                (self.project_id, revision, status),
            ).fetchone()
        return _run(row) if row else None

    def previous_succeeded(self, run: dict[str, Any]) -> dict[str, Any] | None:
        """The project's latest succeeded run that started before *run*."""
        with self.store._conn() as conn:
            row = conn.execute(
                "SELECT * FROM eval_runs WHERE project_id = ? AND status = 'succeeded' "
                "AND id != ? AND (started_at < ? OR (started_at = ? AND id < ?)) "
                "ORDER BY started_at DESC, id DESC LIMIT 1",
                (self.project_id, run["id"], run["started_at"], run["started_at"], run["id"]),
            ).fetchone()
        return _run(row) if row else None

    def results(self, run_id: str) -> list[dict[str, Any]]:
        with self.store._conn() as conn:
            rows = conn.execute(
                "SELECT r.* FROM eval_results r JOIN eval_runs u ON u.id = r.run_id "
                "WHERE r.run_id = ? AND u.project_id = ? ORDER BY r.seq",
                (run_id, self.project_id),
            ).fetchall()
        return [_result(r) for r in rows]
