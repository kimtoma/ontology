# SPDX-License-Identifier: MIT
"""Store backends: where the job/source store lives and how a connection to it behaves.

:class:`SqliteBackend` is exactly what ``Store._open/_conn/_immediate`` did before (moved,
not changed). :class:`PostgresBackend` (``ONTOLOGY_STORE=postgres``) runs the same SQL
text on a pooled psycopg 3 connection inside the schema ``onto_store``: a thin
:class:`PgConn` turns ``?`` into ``%s`` (and a literal ``%`` into ``%%``) and returns rows
usable by index and by name like ``sqlite3.Row``.

The Postgres schema is the v24 baseline in :mod:`ontology.store.pg_schema`.
"""

from __future__ import annotations

import atexit
import os
import re
import socket
import sqlite3
import threading
import time
import uuid
import weakref
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any

import psycopg
import psycopg.conninfo
import psycopg.sql
from psycopg import errors as pg_errors

from ontology.store.pg_schema import PG_BASELINE_V24, PG_MIGRATIONS

if TYPE_CHECKING:
    from ontology.config import Settings

#: Busy timeout of every store connection (ms) and the bounded retry for lock errors
#: SQLite does not route through the busy handler (switching a new database to WAL).
BUSY_TIMEOUT_MS = 30_000
LOCK_RETRIES = 60
#: Total wait for a store lock across all attempts (``ONTOLOGY_STORE_LOCK_TIMEOUT_S``).
DEFAULT_LOCK_TIMEOUT_S = 120.0


class StoreLocked(sqlite3.OperationalError):
    """The store stayed locked past ``ONTOLOGY_STORE_LOCK_TIMEOUT_S``."""


#: Backend-neutral exception classes for ``except`` clauses in store code: each is a tuple
#: of the sqlite3 and the psycopg class, so ``except IntegrityError`` catches a constraint
#: violation from either driver (:class:`StoreLocked` is an ``OperationalError``).
IntegrityError = (sqlite3.IntegrityError, pg_errors.IntegrityError)
OperationalError = (sqlite3.OperationalError, pg_errors.OperationalError)
DatabaseError = (sqlite3.Error, psycopg.Error)
#: "the table or column is not there (yet)": SQLite says OperationalError, Postgres raises
#: UndefinedTable / UndefinedColumn (ProgrammingError subclasses).
MissingObject = (
    sqlite3.OperationalError,
    pg_errors.UndefinedTable,
    pg_errors.UndefinedColumn,
)


def is_unique_violation(exc: BaseException) -> bool:
    """Is *exc* a UNIQUE / PRIMARY KEY violation (either driver)?"""
    if isinstance(exc, pg_errors.UniqueViolation):
        return True
    return isinstance(exc, sqlite3.IntegrityError) and "UNIQUE" in str(exc)


def store_lock_timeout_s() -> float:
    raw = os.environ.get("ONTOLOGY_STORE_LOCK_TIMEOUT_S", "").strip()
    try:
        value = float(raw) if raw else DEFAULT_LOCK_TIMEOUT_S
    except ValueError:
        return DEFAULT_LOCK_TIMEOUT_S
    return value if value > 0 else DEFAULT_LOCK_TIMEOUT_S


def _locked(exc: sqlite3.OperationalError) -> bool:
    text = str(exc).lower()
    return "locked" in text or "busy" in text


def _retry_locked(fn: Any, conn: sqlite3.Connection, what: str) -> Any:
    """Run *fn*, retrying "database is locked" with capped exponential backoff, all within
    one monotonic deadline (``ONTOLOGY_STORE_LOCK_TIMEOUT_S``): each attempt's
    busy_timeout is capped to the time left, so a lock that never clears fails after the
    deadline (:class:`StoreLocked`) instead of after every attempt's full busy timeout."""
    timeout = store_lock_timeout_s()
    deadline = time.monotonic() + timeout
    last: sqlite3.OperationalError | None = None
    for attempt in range(LOCK_RETRIES):
        left = deadline - time.monotonic()
        if left <= 0:
            break
        conn.execute(f"PRAGMA busy_timeout={max(1, min(BUSY_TIMEOUT_MS, int(left * 1000)))}")
        try:
            return fn()
        except sqlite3.OperationalError as exc:
            if not _locked(exc):
                raise
            last = exc
        time.sleep(max(0.0, min(0.5, 0.005 * 2**attempt, deadline - time.monotonic())))
    raise StoreLocked(
        f"the Ontology store is locked ({what}) for more than {timeout:.0f}s: another "
        "process holds a write transaction on ontology.db (see `onto status` / running "
        "jobs); retry later or raise ONTOLOGY_STORE_LOCK_TIMEOUT_S"
    ) from last


def _ensure_wal(conn: sqlite3.Connection) -> None:
    """WAL mode, set once per database. Changing the journal mode needs an exclusive lock
    and fails with "database is locked" *without* waiting on the busy handler when another
    connection is opening the same fresh database, so it is retried."""

    def apply() -> None:
        if str(conn.execute("PRAGMA journal_mode").fetchone()[0]).lower() != "wal":
            conn.execute("PRAGMA journal_mode=WAL")

    _retry_locked(apply, conn, "switching to WAL")


class _SessionState:
    """One thread's :meth:`Store.session`: an idle connection per mode, and the modes
    whose connection a call is using right now (a nested call opens its own)."""

    def __init__(self) -> None:
        self.depth = 0
        self.idle: dict[str, sqlite3.Connection] = {}
        self.busy: set[str] = set()

    def take(self, mode: str, opener: Callable[[], sqlite3.Connection]) -> sqlite3.Connection:
        conn = self.idle.pop(mode, None) or opener()
        self.busy.add(mode)
        return conn

    def give_back(self, mode: str, conn: sqlite3.Connection, *, keep: bool) -> None:
        self.busy.discard(mode)
        if keep and self.depth > 0:
            self.idle[mode] = conn
        else:
            _close_quietly(conn)

    def close_all(self) -> None:
        for conn in self.idle.values():
            _close_quietly(conn)
        self.idle.clear()


def _close_quietly(conn: sqlite3.Connection) -> None:
    try:
        if conn.in_transaction:
            conn.rollback()
    except sqlite3.Error:
        pass
    finally:
        conn.close()


# --- SQLite -----------------------------------------------------------------------


class SqliteBackend:
    """The store as one SQLite file (WAL, a short connection per call)."""

    dialect = "sqlite"

    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def _open(self, *, autocommit: bool) -> sqlite3.Connection:
        """A new store connection: busy timeout, WAL, foreign keys on."""
        if autocommit:
            conn = sqlite3.connect(self.path, timeout=BUSY_TIMEOUT_MS / 1000, isolation_level=None)
        else:
            conn = sqlite3.connect(self.path, timeout=BUSY_TIMEOUT_MS / 1000)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
            if not autocommit:
                _ensure_wal(conn)
            conn.execute("PRAGMA foreign_keys=ON")
        except BaseException:
            conn.close()
            raise
        return conn

    @contextmanager
    def conn(self, state: _SessionState | None) -> Iterator[Any]:
        mode = "deferred"
        if state is not None and mode not in state.busy:
            conn = state.take(mode, lambda: self._open(autocommit=False))
            ok = False
            try:
                with conn:  # one transaction per call
                    yield conn
                ok = not conn.in_transaction
            except sqlite3.Error:
                raise
            except BaseException:
                ok = not conn.in_transaction
                raise
            finally:
                state.give_back(mode, conn, keep=ok)
            return
        conn = self._open(autocommit=False)
        try:
            with conn:  # one transaction per call
                yield conn
        finally:
            conn.close()

    @contextmanager
    def immediate(self, state: _SessionState | None) -> Iterator[Any]:
        """A connection inside ``BEGIN IMMEDIATE`` (write lock up front): check-then-write
        sequences in it are atomic across threads and processes."""
        mode = "immediate"
        shared = state is not None and mode not in state.busy
        if shared:
            assert state is not None
            conn = state.take(mode, lambda: self._open(autocommit=True))
        else:
            conn = self._open(autocommit=True)
        ok = False
        try:
            _retry_locked(lambda: conn.execute("BEGIN IMMEDIATE"), conn, "write transaction")
            conn.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
            try:
                yield conn
                conn.execute("COMMIT")
            except BaseException:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise
            ok = True
        except sqlite3.Error:
            raise
        except BaseException:
            ok = not conn.in_transaction
            raise
        finally:
            if shared:
                assert state is not None
                state.give_back(mode, conn, keep=ok)
            else:
                conn.close()


# --- Postgres ---------------------------------------------------------------------

PG_SCHEMA = "onto_store"
_SCHEMA_RE = re.compile(r"onto_store[a-z0-9_]{0,40}")
#: ``pg_advisory_xact_lock`` keys: the store-wide write lock, and the baseline creation.
WRITE_LOCK_KEY = 0x4F4E544F5F57  # "ONTO_W"
MIGRATE_LOCK_KEY = 0x4F4E544F5F4D  # "ONTO_M"
BASELINE_VERSION = 24
#: The current store schema version (the baseline plus :data:`PG_MIGRATIONS`).
SCHEMA_VERSION = max(PG_MIGRATIONS, default=BASELINE_VERSION)

#: ``<host>:<pid>:<process-start uuid>``: who holds a lease (shared mode).
PROCESS_OWNER = f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex}"


class Row(tuple):  # type: ignore[type-arg]
    """A result row usable by index and by (case-insensitive) name, like ``sqlite3.Row``:
    ``keys()``, ``row["a"]``, ``row[0]``, ``dict(row)``, iteration over the values."""

    _keys: tuple[str, ...]
    _index: dict[str, int]

    def __new__(cls, keys: tuple[str, ...], index: dict[str, int], values: Any) -> Row:
        obj = super().__new__(cls, values)
        obj._keys = keys
        obj._index = index
        return obj

    def keys(self) -> list[str]:
        return list(self._keys)

    def __getitem__(self, key: Any) -> Any:
        if isinstance(key, str):
            try:
                return tuple.__getitem__(self, self._index[key.lower()])
            except KeyError:
                raise IndexError("No item with that key") from None
        return tuple.__getitem__(self, key)


def _row_factory(cursor: Any) -> Callable[[Any], Row]:
    desc = cursor.description or []
    keys = tuple(d.name for d in desc)
    index = {k.lower(): i for i, k in enumerate(keys)}
    return lambda values: Row(keys, index, values)


def translate_sql(sql: str) -> str:
    """SQLite text to psycopg text: ``?`` -> ``%s`` and a literal ``%`` -> ``%%`` (so a
    ``LIKE '%x%'`` survives). A ``?`` inside a single-quoted literal stays a literal."""
    out: list[str] = []
    in_literal = False
    for ch in sql:
        if ch == "'":
            in_literal = not in_literal
            out.append(ch)
        elif ch == "%":
            out.append("%%")
        elif ch == "?" and not in_literal:
            out.append("%s")
        else:
            out.append(ch)
    return "".join(out)


class PgConn:
    """A psycopg connection (autocommit, inside a transaction opened by the backend) with
    the ``sqlite3`` calling convention the store code uses."""

    dialect = "postgres"

    def __init__(self, raw: psycopg.Connection[Any]) -> None:
        self._raw = raw

    def execute(self, sql: str, params: Any = ()) -> Any:
        # params is always a sequence: psycopg does not parse a query without params, so a
        # literal ``%%`` would stay doubled
        return self._raw.execute(translate_sql(sql).encode(), tuple(params))  # type: ignore[arg-type]

    def executemany(self, sql: str, seq: Any) -> Any:
        cur = self._raw.cursor()
        cur.executemany(translate_sql(sql).encode(), [tuple(p) for p in seq])  # type: ignore[arg-type]
        return cur

    def savepoint(self) -> Any:
        return self._raw.transaction()


def insert_returning_id(conn: Any, sql: str, params: Any = ()) -> int:
    """Run an INSERT and return the new row's ``id``. SQLite: the plain statement and
    ``lastrowid`` (no ``RETURNING``, which needs SQLite 3.35); Postgres: ``RETURNING id``."""
    if getattr(conn, "dialect", "sqlite") == "postgres":
        text = sql.rstrip().rstrip(";").rstrip()
        row = conn.execute(f"{text} RETURNING id", params).fetchone()
        if row is None:
            raise RuntimeError(f"the statement returned no row to read an id from: {text[:80]!r}")
        return int(row[0])
    cur = conn.execute(sql, params)
    return int(cur.lastrowid)


@contextmanager
def savepoint(conn: Any) -> Iterator[None]:
    """A nested unit inside a transaction that can fail without poisoning the outer one
    (Postgres aborts the whole transaction on any error; SQLite does not)."""
    if isinstance(conn, PgConn):
        with conn.savepoint():
            yield
        return
    name = "sp_" + uuid.uuid4().hex[:8]
    conn.execute(f"SAVEPOINT {name}")
    try:
        yield
    except BaseException:
        conn.execute(f"ROLLBACK TO {name}")
        conn.execute(f"RELEASE {name}")
        raise
    conn.execute(f"RELEASE {name}")


_POOLS: dict[tuple[str, str], Any] = {}
_POOLS_LOCK = threading.Lock()


def _pool_for(conninfo: str, schema: str, size: int) -> Any:
    from psycopg_pool import ConnectionPool

    key = (conninfo, schema)
    with _POOLS_LOCK:
        pool = _POOLS.get(key)
        if pool is None:
            pool = ConnectionPool(
                conninfo,
                min_size=1,
                max_size=size,
                kwargs={
                    "autocommit": True,
                    "row_factory": _row_factory,
                    "options": f"-c search_path={schema}",
                },
                check=ConnectionPool.check_connection,
                open=True,
                name=f"ontology-store-{schema}",
            )
            _POOLS[key] = pool
        return pool


#: The backends (instances) using each pool: closing one backend closes the shared pool only
#: when no other live instance uses it.
_POOL_USERS: dict[tuple[str, str], weakref.WeakSet[Any]] = {}

#: The connection this thread holds, per (conninfo, schema): a pooled connection is shared by
#: every backend instance of the same store, so is the nesting.
_HELD = threading.local()


class _Held:
    """A connection a thread holds inside :meth:`PostgresBackend.conn` / ``immediate``;
    *locked*: the store-wide advisory lock is held by its transaction."""

    __slots__ = ("conn", "locked")

    def __init__(self, conn: Any, locked: bool) -> None:
        self.conn, self.locked = conn, locked


def _held_map() -> dict[tuple[str, str], _Held]:
    found = getattr(_HELD, "map", None)
    if found is None:
        found = _HELD.map = {}
    return found


def close_pools() -> None:
    with _POOLS_LOCK:
        pools = list(_POOLS.values())
        _POOLS.clear()
    for pool in pools:
        pool.close()


atexit.register(close_pools)


class PostgresBackend:
    """The store as the schema ``onto_store`` of the catalog database (pooled)."""

    dialect = "postgres"

    def __init__(
        self,
        *,
        host: str,
        port: int,
        user: str,
        password: str,
        database: str,
        schema: str = PG_SCHEMA,
        pool_size: int | None = None,
    ) -> None:
        if not _SCHEMA_RE.fullmatch(schema):
            raise ValueError(f"the store schema must be named onto_store*, got {schema!r}")
        self.schema = schema
        self._conninfo = psycopg.conninfo.make_conninfo(
            host=host, port=port, user=user, password=password, dbname=database
        )
        self._size = pool_size or int(os.environ.get("ONTOLOGY_STORE_POOL", "10") or 10)
        self._key = (self._conninfo, schema)
        self.pool = _pool_for(self._conninfo, schema, self._size)
        with _POOLS_LOCK:
            _POOL_USERS.setdefault(self._key, weakref.WeakSet()).add(self)

    @classmethod
    def from_settings(cls, settings: Settings, *, schema: str = PG_SCHEMA) -> PostgresBackend:
        return cls(
            host=settings.postgres_host,
            port=settings.postgres_port,
            user=settings.postgres_user,
            password=settings.postgres_password,
            database=settings.postgres_database,
            schema=schema,
            pool_size=settings.store_pool,
        )

    def _take_lock(self, raw: Any, timeout: float) -> None:
        """The store-wide advisory lock for the rest of *raw*'s transaction; a wait past the
        lock timeout raises ``LockNotAvailable``."""
        raw.execute(
            "SELECT set_config('lock_timeout', %s, true)", (f"{max(1, int(timeout * 1000))}ms",)
        )
        raw.execute("SELECT pg_advisory_xact_lock(%s)", (WRITE_LOCK_KEY,))

    @staticmethod
    def _locked_error(timeout: float) -> StoreLocked:
        return StoreLocked(
            f"the Ontology store is locked (write transaction) for more than "
            f"{timeout:.0f}s: another node holds the store write lock; retry later or "
            "raise ONTOLOGY_STORE_LOCK_TIMEOUT_S"
        )

    @contextmanager
    def conn(self, state: _SessionState | None) -> Iterator[Any]:
        """One transaction per call (a pooled connection; never ``with conn:``, which
        would close it). A thread already inside :meth:`conn` / :meth:`immediate` of this
        store (through any backend instance) reuses the connection it holds as a nested
        unit -- a savepoint, so a nested unit that raises rolls back only itself, like
        sqlite3's per-unit transactions -- instead of taking a second one from the pool (with
        a small pool, every thread holding one and waiting for another would wait for ever)."""
        held = _held_map().get(self._key)
        if held is not None:
            with held.conn.savepoint():
                yield held.conn
            return
        with self.pool.connection() as raw, raw.transaction():
            conn = PgConn(raw)
            _held_map()[self._key] = _Held(conn, False)
            try:
                yield conn
            finally:
                _held_map().pop(self._key, None)

    @contextmanager
    def immediate(self, state: _SessionState | None) -> Iterator[Any]:
        """A transaction holding the store-wide advisory lock: check-then-write sequences
        are atomic across threads, processes and nodes. A wait past
        ``ONTOLOGY_STORE_LOCK_TIMEOUT_S`` is a :class:`StoreLocked`. Nested in a unit this
        thread already holds, it takes the lock on that same transaction (when it does not
        hold it yet) and runs as a savepoint."""
        timeout = store_lock_timeout_s()
        held = _held_map().get(self._key)
        if held is not None:
            if not held.locked:
                try:
                    with held.conn.savepoint():
                        self._take_lock(held.conn._raw, timeout)
                except pg_errors.LockNotAvailable as exc:
                    raise self._locked_error(timeout) from exc
                held.locked = True
            with held.conn.savepoint():
                yield held.conn
            return
        try:
            with self.pool.connection() as raw, raw.transaction():
                self._take_lock(raw, timeout)
                conn = PgConn(raw)
                _held_map()[self._key] = _Held(conn, True)
                try:
                    yield conn
                finally:
                    _held_map().pop(self._key, None)
        except pg_errors.LockNotAvailable as exc:
            raise self._locked_error(timeout) from exc

    def migrate_baseline(self, *, default_project_id: str, now: str) -> int:
        """Create the v24 baseline once and bring it to the current version. Concurrent
        starters queue on an advisory lock; the later ones find the tables (and the version)
        and return. A store created at v24 migrates here too."""
        schema = psycopg.sql.Identifier(self.schema)
        timeout = store_lock_timeout_s()
        try:
            return self._migrate_baseline(schema, default_project_id, now, timeout)
        except pg_errors.LockNotAvailable as exc:
            raise StoreLocked(
                f"another node holds the store migration lock for more than {timeout:.0f}s; "
                "retry later or raise ONTOLOGY_STORE_LOCK_TIMEOUT_S"
            ) from exc

    def _migrate_baseline(
        self, schema: Any, default_project_id: str, now: str, timeout: float
    ) -> int:
        with self.pool.connection() as raw, raw.transaction():
            raw.execute(
                "SELECT set_config('lock_timeout', %s, true)",
                (f"{max(1, int(timeout * 1000))}ms",),
            )
            raw.execute("SELECT pg_advisory_xact_lock(%s)", (MIGRATE_LOCK_KEY,))
            raw.execute(psycopg.sql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(schema))
            have = raw.execute("SELECT to_regclass('schema_version')").fetchone()[0]  # type: ignore[index]
            if have is None:
                for statement in PG_BASELINE_V24:
                    raw.execute(statement)  # type: ignore[call-overload]
                raw.execute(
                    "INSERT INTO schema_version (version, applied_at) VALUES (%s, %s) "
                    "ON CONFLICT (version) DO NOTHING",
                    (BASELINE_VERSION, now),
                )
                raw.execute(
                    "INSERT INTO projects (id, slug, name, description, created_at) "
                    "VALUES (%s, 'default', 'default', '', %s) ON CONFLICT (id) DO NOTHING",
                    (default_project_id, now),
                )
                raw.execute(
                    "INSERT INTO store_meta (key, value) VALUES ('default_project_id', %s) "
                    "ON CONFLICT (key) DO NOTHING",
                    (default_project_id,),
                )
                raw.execute(
                    "INSERT INTO store_meta (key, value) "
                    "VALUES ('default_project_slug_pending', '1') ON CONFLICT (key) DO NOTHING"
                )
            version = raw.execute("SELECT max(version) FROM schema_version").fetchone()[0]  # type: ignore[index]
            if version is None:
                raise RuntimeError(
                    f"the schema_version table of the store schema {self.schema!r} is empty: "
                    "the baseline was never completed; drop the schema and start again"
                )
            for target in sorted(PG_MIGRATIONS):
                if target <= version:
                    continue
                for statement in PG_MIGRATIONS[target]:
                    raw.execute(statement)  # type: ignore[call-overload]
                raw.execute(
                    "INSERT INTO schema_version (version, applied_at) VALUES (%s, %s) "
                    "ON CONFLICT (version) DO NOTHING",
                    (target, now),
                )
                version = target
        if version != SCHEMA_VERSION:
            raise RuntimeError(
                f"postgres store schema is at v{version}, expected v{SCHEMA_VERSION}"
            )
        return int(version)

    def exists(self, *, timeout: float = 30.0) -> bool:
        """Has the baseline been created (reads only; never creates the schema)?"""
        with self.pool.connection(timeout=timeout) as raw:
            return raw.execute("SELECT to_regclass('schema_version')").fetchone()[0] is not None  # type: ignore[index]

    def drop_schema(self) -> None:
        """Test helper: drop this backend's schema (refuses anything but ``onto_store_*``)."""
        if self.schema == PG_SCHEMA:
            raise RuntimeError("refusing to drop the real store schema")
        with self.pool.connection() as raw:
            raw.execute(
                psycopg.sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(
                    psycopg.sql.Identifier(self.schema)
                )
            )

    def close(self) -> None:
        """Stop using the store. The pool is shared by every backend instance of the same
        store, so it is closed only when no other live instance uses it (the rest wait for
        :func:`close_pools` at exit)."""
        with _POOLS_LOCK:
            users = _POOL_USERS.get(self._key)
            if users is not None:
                users.discard(self)
            if users:
                return
            _POOL_USERS.pop(self._key, None)
            pool = _POOLS.pop(self._key, None)
        if pool is not None:
            pool.close()


Backend = SqliteBackend | PostgresBackend


def backend_for(settings: Settings, path: Path) -> Backend:
    """The backend ``ONTOLOGY_STORE`` selects (*path*: the SQLite file)."""
    if settings.store_backend == "postgres":
        # ONTOLOGY_STORE_SCHEMA: tests only (any onto_store* name); the product uses onto_store
        schema = os.environ.get("ONTOLOGY_STORE_SCHEMA", "").strip() or PG_SCHEMA
        return PostgresBackend.from_settings(settings, schema=schema)
    return SqliteBackend(path)
