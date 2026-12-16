# SPDX-License-Identifier: MIT
"""State several service processes share through the store (``ONTOLOGY_STORE=postgres``).

Everything here is used in *shared mode* only; with the SQLite store the callers keep the
single-process code paths (pid liveness, in-memory flags, local log files), so none of
these methods runs and the new columns and tables stay empty.

Time: every expiry and staleness decision in shared mode is made by the database clock
(``clock_timestamp()``), never by the host's, so a node whose clock jumps (or whose process
was suspended) cannot judge another node's lease or run wrongly.
"""

from __future__ import annotations

import hashlib
import logging
import secrets
from typing import Any

logger = logging.getLogger("ontology.store.shared")

#: A run (or evaluation run) whose owner has not heartbeaten for this long is stale: the one
#: constant behind every staleness decision in shared mode (the lease TTL is the same).
RUN_HEARTBEAT_TTL_S = 120.0
#: Consecutive failed heartbeats after which a run marks itself to stop at its next step.
HEARTBEAT_MAX_FAILURES = 3

#: The ISO timestamp (UTC, milliseconds) of the database clock, as written by ``now_iso()``.
DB_NOW_ISO = (
    "to_char(clock_timestamp() AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.MS\"+00:00\"')"
)
#: Seconds since the owner's last heartbeat (the start for a run that never beat), judged by
#: the database clock.
HEARTBEAT_AGE = (
    "(extract(epoch FROM clock_timestamp()) - "
    "extract(epoch FROM coalesce(heartbeat_at, started_at)::timestamptz))"
)
ACTIVE = "('pending', 'running')"


class RunFenced(RuntimeError):
    """The run no longer belongs to this process (it was reaped, or taken over): it must
    stop without writing anything more."""


def split_owner(owner: str | None) -> tuple[str, int, str] | None:
    """``(host, pid, start uuid)`` of an owner id ``<host>:<pid>:<uuid>``; None when it is
    not one (a run from before v25, or one written by a CLI of another version)."""
    if not owner:
        return None
    host, _, rest = owner.rpartition(":")  # rest = the start uuid
    host, _, pid = host.rpartition(":")
    try:
        return host, int(pid), rest
    except ValueError:
        return None


def hash_key(key: str) -> str:
    """What the store keeps instead of an email or an address (``rate_windows.key``)."""
    return hashlib.sha256(key.encode("utf-8", errors="replace")).hexdigest()


def clean_line(line: str) -> str:
    """A log line Postgres text accepts: no NUL, valid UTF-8 (lone surrogates replaced)."""
    return line.replace("\x00", "").encode("utf-8", errors="replace").decode("utf-8")


class SharedState:
    """Mixed into :class:`ontology.store.db.Store`: owner, heartbeat, fencing, cancel, run
    logs, rate windows, seen tokens and shared secrets (Postgres only)."""

    # attributes the Store provides
    owner_id: str
    _backend: Any

    @property
    def shared(self) -> bool:
        """Is this store the shared (Postgres) one?"""
        return bool(self._backend.dialect == "postgres")

    # --- the database clock --------------------------------------------------------

    def db_now(self) -> float:
        """The database clock, epoch seconds (Postgres; the host clock for SQLite)."""
        if not self.shared:
            import time

            return time.time()
        with self._conn() as conn:  # type: ignore[attr-defined]
            return float(conn.execute("SELECT extract(epoch FROM clock_timestamp())").fetchone()[0])

    # --- run heartbeat, state, fencing, cancel -------------------------------------

    def heartbeat_runs(self) -> int:
        """Refresh the heartbeat of every active run and evaluation run this owner holds
        (one statement each; called from the lease heartbeat thread). The count refreshed."""
        total = 0
        with self._conn() as conn:  # type: ignore[attr-defined]
            total += conn.execute(
                f"UPDATE runs SET heartbeat_at = {DB_NOW_ISO} "
                f"WHERE owner = ? AND status IN {ACTIVE}",
                (self.owner_id,),
            ).rowcount
            total += conn.execute(
                f"UPDATE eval_runs SET heartbeat_at = {DB_NOW_ISO} "
                "WHERE owner = ? AND status = 'running'",
                (self.owner_id,),
            ).rowcount
        return total

    def run_state(self, run_id: str) -> dict[str, Any] | None:
        """``owner``, ``status``, ``cancel_requested`` and ``age_s`` (seconds since the
        owner's last heartbeat, by the database clock) of a run; None when unknown."""
        with self._conn() as conn:  # type: ignore[attr-defined]
            row = conn.execute(
                f"SELECT owner, status, cancel_requested, {HEARTBEAT_AGE} AS age_s "
                "FROM runs WHERE id = ?",
                (run_id,),
            ).fetchone()
        if row is None:
            return None
        return {
            "owner": row["owner"],
            "status": row["status"],
            "cancel_requested": bool(row["cancel_requested"]),
            "age_s": None if row["age_s"] is None else float(row["age_s"]),
        }

    def run_still_mine(self, run_id: str) -> bool:
        """The fence: does the store still say *run_id* is active and held by this owner?
        Always True with the SQLite store (one process, nobody else reaps)."""
        if not self.shared:
            return True
        state = self.run_state(run_id)
        if state is None:
            return False
        return state["owner"] == self.owner_id and state["status"] in ("pending", "running")

    def run_cancel_requested(self, run_id: str) -> bool:
        """Has anyone (this or another process) asked to cancel the run? (shared mode)"""
        state = self.run_state(run_id)
        return bool(state and state["cancel_requested"])

    def request_run_cancel(self, run_id: str, *, project_id: str | None = None) -> bool:
        """Set the cancel flag of an active run (of the project); False when there is none.
        The owner stops at its next top-level step."""
        sql = f"UPDATE runs SET cancel_requested = 1 WHERE id = ? AND status IN {ACTIVE}"
        args: list[Any] = [run_id]
        if project_id is not None:
            sql += " AND project_id = ?"
            args.append(project_id)
        with self._conn() as conn:  # type: ignore[attr-defined]
            return bool(conn.execute(sql, args).rowcount)

    def reap_if_stale(self, run_id: str, error: str, *, ttl: float = RUN_HEARTBEAT_TTL_S) -> bool:
        """Fail the active run *if it is still stale at this moment* (its owner's heartbeat
        is older than *ttl* by the database clock): one atomic statement, so an owner that
        heartbeats right now keeps its run. True when this call reaped it."""
        with self._conn() as conn:  # type: ignore[attr-defined]
            done = conn.execute(
                f"UPDATE runs SET status = 'failed', error = ?, finished_at = {DB_NOW_ISO} "
                f"WHERE id = ? AND status IN {ACTIVE} AND {HEARTBEAT_AGE} > ?",
                (error, run_id, ttl),
            ).rowcount
        return bool(done)

    # --- leases others hold ------------------------------------------------------------

    def live_leases(self) -> list[Any]:
        """Every lease row that has not expired (database clock), oldest first."""
        with self._conn() as conn:  # type: ignore[attr-defined]
            return conn.execute(  # type: ignore[no-any-return]
                "SELECT project_id, source_name, operation, pid, owner FROM source_leases "
                "WHERE expires_at > extract(epoch FROM clock_timestamp()) "
                "ORDER BY acquired_at, source_name"
            ).fetchall()

    def claim_idle_lease(self, operation: str, *, ttl: float = 120.0) -> str:
        """Hold the whole installation for *operation* (a restart, a sample load): only when
        no lease of any project is live and no run is active; the held lease is the global
        build gate (``*engine*``), so builds, exports and applies on every node wait. Raises
        :class:`~ontology.store.db.SourceBusy` otherwise."""
        from ontology.store.db import SourceBusy

        with self._immediate() as conn:  # type: ignore[attr-defined]
            row = conn.execute(
                "SELECT source_name, operation, pid FROM source_leases WHERE expires_at > "
                "extract(epoch FROM clock_timestamp()) ORDER BY acquired_at LIMIT 1"
            ).fetchone()
            if row is not None:
                raise SourceBusy(row["source_name"], row["operation"], row["pid"])
            active = conn.execute(
                f"SELECT kind FROM runs WHERE status IN {ACTIVE} LIMIT 1"
            ).fetchone()
            if active is not None:
                raise SourceBusy("*runs*", active["kind"], 0)
            return self.acquire_leases(  # type: ignore[attr-defined,no-any-return]
                ["*engine*"],
                operation,
                ttl=ttl,
                project_id=self.default_project_id,  # type: ignore[attr-defined]
            )

    # --- run logs -------------------------------------------------------------------

    def last_log_seq(self, run_id: str) -> int:
        with self._conn() as conn:  # type: ignore[attr-defined]
            return int(
                conn.execute(
                    "SELECT coalesce(max(seq), 0) FROM run_logs WHERE run_id = ?", (run_id,)
                ).fetchone()[0]
            )

    def append_run_logs(self, run_id: str, rows: list[tuple[int, str, str]]) -> None:
        """Write ``(seq, ts, line)`` rows (lines cleaned for Postgres text)."""
        if not rows:
            return
        with self._conn() as conn:  # type: ignore[attr-defined]
            conn.executemany(
                "INSERT INTO run_logs (run_id, seq, ts, line) VALUES (?, ?, ?, ?) "
                "ON CONFLICT (run_id, seq) DO NOTHING",
                [(run_id, seq, ts, clean_line(line)) for seq, ts, line in rows],
            )

    def read_run_logs(
        self, run_id: str, after_seq: int = 0, limit: int = 1000
    ) -> list[tuple[int, str]]:
        """``(seq, line)`` after *after_seq*, oldest first."""
        with self._conn() as conn:  # type: ignore[attr-defined]
            rows = conn.execute(
                "SELECT seq, line FROM run_logs WHERE run_id = ? AND seq > ? ORDER BY seq LIMIT ?",
                (run_id, after_seq, limit),
            ).fetchall()
        return [(int(r[0]), r[1]) for r in rows]

    def prune_run_logs(self, project_id: str, keep: int) -> int:
        """Keep the logs of the project's *keep* newest runs; the rows deleted."""
        with self._conn() as conn:  # type: ignore[attr-defined]
            return int(
                conn.execute(
                    "DELETE FROM run_logs WHERE run_id IN (SELECT id FROM runs WHERE "
                    "project_id = ? AND id NOT IN (SELECT id FROM runs WHERE project_id = ? "
                    "ORDER BY started_at DESC NULLS LAST, id DESC LIMIT ?))",
                    (project_id, project_id, max(0, keep)),
                ).rowcount
            )

    def delete_run_logs(self, run_ids: list[str]) -> None:
        if not run_ids:
            return
        with self._conn() as conn:  # type: ignore[attr-defined]
            conn.executemany("DELETE FROM run_logs WHERE run_id = ?", [(r,) for r in run_ids])

    # --- failed-login windows --------------------------------------------------------

    def rate_hit(self, key: str, window_s: float) -> None:
        """Count one failed attempt of *key* in the current window (database clock); old
        windows of the key are pruned."""
        window = max(1, int(window_s))
        with self._immediate() as conn:  # type: ignore[attr-defined]
            now = float(conn.execute("SELECT extract(epoch FROM clock_timestamp())").fetchone()[0])
            start = int(now // window) * window
            hashed = hash_key(key)
            conn.execute(
                "INSERT INTO rate_windows (key, window_start, count) VALUES (?, ?, 1) "
                "ON CONFLICT (key, window_start) DO UPDATE SET count = rate_windows.count + 1",
                (hashed, start),
            )
            conn.execute(
                "DELETE FROM rate_windows WHERE key = ? AND window_start < ?",
                (hashed, start - window),
            )

    def rate_count(self, key: str, window_s: float) -> tuple[float, float]:
        """``(attempts in the sliding window, seconds until the oldest bucket ends)``:
        the current fixed window plus the previous one weighted by its remaining overlap."""
        window = max(1, int(window_s))
        with self._conn() as conn:  # type: ignore[attr-defined]
            now = float(conn.execute("SELECT extract(epoch FROM clock_timestamp())").fetchone()[0])
            start = int(now // window) * window
            rows = conn.execute(
                "SELECT window_start, count FROM rate_windows WHERE key = ? AND window_start >= ?",
                (hash_key(key), start - window),
            ).fetchall()
        current = sum(r["count"] for r in rows if r["window_start"] == start)
        previous = sum(r["count"] for r in rows if r["window_start"] < start)
        overlap = 1.0 - (now - start) / window
        return current + previous * overlap, start + window - now

    def rate_forget(self, key: str, window_s: float) -> None:
        """Take back one attempt of *key* in the current window (a reservation that turned
        out fine)."""
        window = max(1, int(window_s))
        with self._immediate() as conn:  # type: ignore[attr-defined]
            now = float(conn.execute("SELECT extract(epoch FROM clock_timestamp())").fetchone()[0])
            conn.execute(
                "UPDATE rate_windows SET count = count - 1 "
                "WHERE key = ? AND window_start = ? AND count > 0",
                (hash_key(key), int(now // window) * window),
            )

    def rate_reset(self, key: str) -> None:
        with self._immediate() as conn:  # type: ignore[attr-defined]
            conn.execute("DELETE FROM rate_windows WHERE key = ?", (hash_key(key),))

    # --- seen tokens (SAML assertion replay) -----------------------------------------

    def remember_token(self, token: str, expires_at: float) -> bool:
        """Record *token* until *expires_at* (epoch); False when it was already recorded
        (a replay). Expired rows are pruned by the database clock."""
        with self._immediate() as conn:  # type: ignore[attr-defined]
            conn.execute(
                "DELETE FROM seen_tokens WHERE expires_at < extract(epoch FROM clock_timestamp())"
            )
            return bool(
                conn.execute(
                    "INSERT INTO seen_tokens (id_hash, expires_at) VALUES (?, ?) "
                    "ON CONFLICT (id_hash) DO NOTHING",
                    (hash_key(token), expires_at),
                ).rowcount
            )

    # --- key material shared by every node ---------------------------------------------

    def shared_secret(self, name: str) -> str:
        """The secret *name* kept in ``store_meta`` (created once, under the store write
        lock, so every node derives its keys from the same material). Never log it."""
        key = f"secret:{name}"
        with self._immediate() as conn:  # type: ignore[attr-defined]
            row = conn.execute("SELECT value FROM store_meta WHERE key = ?", (key,)).fetchone()
            if row is not None and len(row[0]) >= 32:
                return str(row[0])
            value = secrets.token_urlsafe(48)
            conn.execute(
                "INSERT INTO store_meta (key, value) VALUES (?, ?) "
                "ON CONFLICT (key) DO UPDATE SET value = excluded.value",
                (key, value),
            )
            return value
