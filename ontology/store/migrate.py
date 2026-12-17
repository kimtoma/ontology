# SPDX-License-Identifier: MIT
"""Copy a SQLite store into an empty Postgres store (``onto store migrate --to postgres``).

The SQLite file is opened read-only and never changed (it stays the backup to go back to).
Every table is copied, parents first (:data:`~ontology.store.pg_schema.PG_TABLE_ORDER`), in
ONE Postgres transaction, reading the SQLite file in ONE snapshot (a read transaction): row
counts and an order-independent hash of EVERY row (the ``rowid`` shim value included) are
compared per table before it commits, so a mismatch (or any error) leaves the target as it
was.
Identity sequences are set past the copied ids (and past SQLite's AUTOINCREMENT
high-water mark), the ``rowid`` shim columns keep SQLite's rowid order.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import psycopg.sql

from ontology.store.backend import SCHEMA_VERSION, PostgresBackend
from ontology.store.pg_schema import PG_ONLY_COLUMNS, PG_TABLE_ORDER

BATCH = 500
#: Seconds a writer of the SQLite file is waited for while the snapshot starts.
SQLITE_BUSY_S = 30.0
#: Test hook: ``(raw connection, table)`` called after a table is copied, before it is verified.
_before_verify: Any = None
#: Rows the freshly created baseline holds (the default project and its meta keys): an
#: otherwise empty target may hold only these.
_SEED_TABLES = ("schema_version", "projects", "store_meta")


class MigrateError(RuntimeError):
    """The migration was refused or failed; nothing was written to the target."""


@dataclass
class TableReport:
    table: str
    source_rows: int
    target_rows: int
    sample_ok: bool


def sqlite_readonly(path: Path) -> sqlite3.Connection:
    """The SQLite store, read-only, in autocommit mode: :func:`copy_store` opens one read
    transaction (``BEGIN``) so every read sees the same snapshot."""
    conn = sqlite3.connect(
        f"file:{path}?mode=ro", uri=True, isolation_level=None, timeout=SQLITE_BUSY_S
    )
    conn.row_factory = sqlite3.Row
    return conn


def source_problems(conn: sqlite3.Connection) -> list[str]:
    """Why the SQLite store cannot be migrated now (empty: it can)."""
    out = []
    version = conn.execute("SELECT max(version) FROM schema_version").fetchone()[0]
    if version != SCHEMA_VERSION:
        out.append(
            f"the SQLite store is at schema v{version}, the migration needs v{SCHEMA_VERSION}"
            " (open it once with the current version, e.g. `onto doctor`)"
        )
    active = conn.execute(
        "SELECT count(*) FROM runs WHERE status IN ('pending', 'queued', 'running')"
    ).fetchone()[0]
    if active:
        out.append(f"{active} run(s) are active: wait for them or cancel them first")
    return out


#: ``store_meta`` keys a shared-mode start creates by itself (the default project's markers,
#: the key material every node derives its local keys from, the worker's "seen" beat): a
#: target holding only these is still empty.
SELF_CREATED_META = frozenset(
    {
        "default_project_id",
        "default_project_slug_pending",
        "secret:internal_key",
        "worker:last_seen",
    }
)
INTERNAL_KEY_META = "secret:internal_key"


def target_has_data(raw: Any, schema: str) -> bool:
    """Does the Postgres store schema hold anything beyond the seeded default project?"""
    have = raw.execute("SELECT to_regclass('schema_version')").fetchone()[0]
    if have is None:
        return False
    for table in PG_TABLE_ORDER:
        if table in _SEED_TABLES:
            continue
        if raw.execute(
            psycopg.sql.SQL("SELECT 1 FROM {} LIMIT 1").format(psycopg.sql.Identifier(table))
        ).fetchone():
            return True
    projects = raw.execute("SELECT id, slug, name, archived_at FROM projects").fetchall()
    if [tuple(p) for p in projects] not in ([], [("prj_default", "default", "default", None)]):
        return True
    keys = {r[0] for r in raw.execute("SELECT key FROM store_meta").fetchall()}
    return not keys <= SELF_CREATED_META


def _columns(conn: sqlite3.Connection, table: str) -> list[str]:
    return [r[1] for r in conn.execute(f"PRAGMA table_info({table})")]


def _pk(conn: sqlite3.Connection, table: str) -> list[str]:
    """The table's identity columns: its PRIMARY KEY, else its first plain UNIQUE index
    (partial and expression indexes do not identify rows), else every column."""
    cols = sorted((r[5], r[1]) for r in conn.execute(f"PRAGMA table_info({table})") if r[5])
    if cols:
        return [c for _, c in cols]
    for r in conn.execute(f"PRAGMA index_list({table})"):
        if not r[2] or r[4]:  # not unique, or partial
            continue
        info = [c[2] for c in conn.execute(f"PRAGMA index_info({r[1]})")]
        if info and all(c is not None for c in info):  # a None name is an expression
            return info
    return _columns(conn, table)


def _norm(value: Any) -> Any:
    if isinstance(value, (bytes, bytearray, memoryview)):
        return "bytes:" + bytes(value).hex()
    if isinstance(value, float):
        return repr(float(value))
    return value


def _digest(rows: list[tuple[Any, ...]]) -> str:
    h = hashlib.sha256()
    for row in rows:
        h.update(json.dumps([_norm(v) for v in row], ensure_ascii=False, default=str).encode())
        h.update(b"\n")
    return h.hexdigest()


def _identity_columns(raw: Any, table: str) -> list[str]:
    return [
        r[0]
        for r in raw.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_schema = "
            "current_schema() AND table_name = %s AND is_identity = 'YES'",
            (table,),
        ).fetchall()
    ]


def copy_store(
    sqlite_path: Path, backend: PostgresBackend, *, internal_key: str | None = None
) -> list[TableReport]:
    """Copy the SQLite store at *sqlite_path* into *backend* (see the module docstring).
    *internal_key*: the SQLite installation's ``run/internal.key``; it becomes the shared
    internal key (replacing one the target created by itself), so the engine, agent and
    CLI keys derived from it keep working. Without it the target's own key is kept.
    Raises :class:`MigrateError` when the source is not migratable, the target holds data, or
    the verification fails (the target is then unchanged)."""
    src = sqlite_readonly(Path(sqlite_path))
    try:
        src.execute("BEGIN")  # one snapshot for the problem check, the copy and the verification
        problems = source_problems(src)
        if problems:
            raise MigrateError("; ".join(problems))
        from ontology.store.db import DEFAULT_PROJECT_ID, now_iso

        backend.migrate_baseline(default_project_id=DEFAULT_PROJECT_ID, now=now_iso())
        reports: list[TableReport] = []
        with backend.pool.connection() as raw, raw.transaction():
            from ontology.store.backend import MIGRATE_LOCK_KEY, WRITE_LOCK_KEY

            raw.execute("SELECT pg_advisory_xact_lock(%s)", (WRITE_LOCK_KEY,))
            raw.execute("SELECT pg_advisory_xact_lock(%s)", (MIGRATE_LOCK_KEY,))
            if target_has_data(raw, backend.schema):
                raise MigrateError(
                    f"the Postgres store (schema {backend.schema}) already holds data; "
                    "migrate into an empty store"
                )
            kept = raw.execute(
                "SELECT value FROM store_meta WHERE key = %s", (INTERNAL_KEY_META,)
            ).fetchone()
            for table in reversed(_SEED_TABLES):  # drop the seeded rows (children first)
                raw.execute(psycopg.sql.SQL("DELETE FROM {}").format(psycopg.sql.Identifier(table)))
            have = {
                r[0]
                for r in src.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table' "
                    "AND name NOT LIKE 'sqlite_%'"
                )
            }
            missing = have - set(PG_TABLE_ORDER)
            if missing:
                raise MigrateError(f"tables the Postgres store does not know: {sorted(missing)}")
            seq = (
                {r[0]: r[1] for r in src.execute("SELECT name, seq FROM sqlite_sequence")}
                if "sqlite_sequence"
                in {r[0] for r in src.execute("SELECT name FROM sqlite_master")}
                else {}
            )
            for table in PG_TABLE_ORDER:
                reports.append(_copy_table(src, raw, table, seq))
            key = internal_key if internal_key and len(internal_key) >= 32 else None
            key = key or (kept[0] if kept else None)
            if key:  # the SQLite installation's key wins; else the target's own survives
                raw.execute(
                    "INSERT INTO store_meta (key, value) VALUES (%s, %s) "
                    "ON CONFLICT (key) DO UPDATE SET value = excluded.value",
                    (INTERNAL_KEY_META, key),
                )
            bad = [r for r in reports if r.source_rows != r.target_rows or not r.sample_ok]
            if bad:
                raise MigrateError(
                    "verification failed for: "
                    + ", ".join(r.table for r in bad)
                    + " (nothing was written)"
                )
        return reports
    finally:
        src.close()


def _copy_table(src: sqlite3.Connection, raw: Any, table: str, seq: dict[str, int]) -> TableReport:
    cols = _columns(src, table)
    shim = [c for (t, c) in PG_ONLY_COLUMNS if t == table and c == "rowid"]
    insert_cols = [*shim, *cols]
    select = ", ".join(["rowid", *[f'"{c}"' for c in cols]] if shim else [f'"{c}"' for c in cols])
    marks = ", ".join(["%s"] * len(insert_cols))
    sql = psycopg.sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
        psycopg.sql.Identifier(table),
        psycopg.sql.SQL(", ").join(psycopg.sql.Identifier(c) for c in insert_cols),
        psycopg.sql.SQL(marks),
    )
    source_rows = src.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
    cur = src.execute(f"SELECT {select} FROM {table} ORDER BY rowid")
    while True:
        batch = cur.fetchmany(BATCH)
        if not batch:
            break
        raw.cursor().executemany(sql, [tuple(r) for r in batch])
    # identity sequences continue after the copied ids (and SQLite's AUTOINCREMENT mark)
    for col in _identity_columns(raw, table):
        floor = seq.get(table, 0) if col == "id" else 0
        raw.execute(
            psycopg.sql.SQL(
                "SELECT setval(pg_get_serial_sequence(%s, %s), "
                "greatest(coalesce((SELECT max({c}) FROM {t}), 0), %s) + 1, false)"
            ).format(c=psycopg.sql.Identifier(col), t=psycopg.sql.Identifier(table)),
            (table, col, floor),
        )
    target_rows = raw.execute(
        psycopg.sql.SQL("SELECT count(*) FROM {}").format(psycopg.sql.Identifier(table))
    ).fetchone()[0]
    if _before_verify is not None:
        _before_verify(raw, table)
    return TableReport(table, source_rows, target_rows, _all_rows_equal(src, raw, table, cols))


def _row_hash(row: Any) -> int:
    payload = json.dumps([_norm(v) for v in row], ensure_ascii=False, default=str)
    return int.from_bytes(hashlib.sha256(payload.encode()).digest(), "big")


def _all_rows_equal(src: sqlite3.Connection, raw: Any, table: str, cols: list[str]) -> bool:
    """Compare EVERY row of *table* on both sides without any ordering (SQLite and Postgres
    order NULLs and text differently): the sum, modulo 2**256, of each row's hash plus the
    row count, read in chunks. Includes the ``rowid`` shim value where the table has one."""
    shim = any(t == table and c == "rowid" for (t, c) in PG_ONLY_COLUMNS)
    names = ["rowid", *cols] if shim else cols
    mod = 1 << 256
    total_a = total_b = count_a = count_b = 0
    select = ", ".join(c if c == "rowid" else f'"{c}"' for c in names)
    cur = src.execute(f"SELECT {select} FROM {table}")
    while batch := cur.fetchmany(BATCH):
        for row in batch:
            total_a = (total_a + _row_hash(tuple(row))) % mod
        count_a += len(batch)
    pg = raw.cursor()
    pg.execute(
        psycopg.sql.SQL("SELECT {} FROM {}").format(
            psycopg.sql.SQL(", ").join(psycopg.sql.Identifier(c) for c in names),
            psycopg.sql.Identifier(table),
        )
    )
    while batch := pg.fetchmany(BATCH):
        for row in batch:
            total_b = (total_b + _row_hash(tuple(row))) % mod
        count_b += len(batch)
    return count_a == count_b and total_a == total_b


def table_counts(path: Path) -> dict[str, int]:
    conn = sqlite_readonly(path)
    try:
        return {t: conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in PG_TABLE_ORDER}
    finally:
        conn.close()
