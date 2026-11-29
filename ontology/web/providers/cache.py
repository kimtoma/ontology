# SPDX-License-Identifier: MIT
"""Response cache of the ``/v1/chat/completions`` router.

Every LLM call of a build (Ontology's extraction/merge/align judges and the engine's own
calls) goes through the router, so a rebuild that sends a request it already sent gets
the earlier answer back without asking the model again.

* **Key**: sha256 of the canonical JSON (sorted keys, no whitespace) of the cache format,
  the package version, the provider, its identity (endpoint, codex reasoning effort), the
  resolved model and the whole request body except the fields that never change an answer
  (:data:`NOT_IN_KEY`). Messages, ``response_format``/schema, tools/``tool_choice``,
  ``max_tokens``, ``temperature``/``top_p``/``seed``, ``stop`` ... are all in it.
* **What is stored**: only good answers. CLI providers: the answer passed the structured
  validation (``ChatResponse.schema_checked``) and was not cut at ``max_tokens``.
  Passthroughs: a 200 body with ``choices[0].message``, not ``finish_reason`` "length",
  whose JSON/tool arguments validate when the request asked for structured output.
  Streaming passthrough requests are never cached (relayed as they arrive). Errors,
  timeouts and failed re-asks are never stored.
* **Storage**: SQLite at ``<home>/cache/llm.db`` (WAL, created on the first store, file
  mode 0600), LRU-pruned to ``ONTOLOGY_LLM_CACHE_MAX_MB``. Short connections per
  operation, run in a thread by the async router.
* **Bypass**: ``ONTOLOGY_LLM_CACHE=off``, the request header ``X-Ontology-LLM-Cache: off``
  (no read, no write), or while a ``onto build --no-cache`` process is alive
  (:func:`no_cache_scope`: a ``<home>/run/llm-cache-bypass/<pid>`` marker the router
  checks; it reaches the engine's calls too, whose HTTP clients Ontology cannot change).

The cache holds model output derived from the user's data: it is as sensitive as the
data directory. ``onto tools clear-llm-cache`` empties it.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import os
import sqlite3
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

from ontology import __version__

logger = logging.getLogger("ontology.providers")

#: Bump when the stored format or the key's meaning changes (old entries then miss).
CACHE_FORMAT = 1
#: Request header: ``off`` bypasses the cache for that request (no read, no write).
#: Responses served from the cache carry it with the value ``hit``.
HEADER = "X-Ontology-LLM-Cache"
#: Request fields that never change the answer (``model`` is replaced by the resolved one).
NOT_IN_KEY = frozenset({"model", "stream", "stream_options", "user", "metadata", "store"})
DEFAULT_MAX_MB = 256
#: Pruning stops at this share of the cap, so the next stores do not prune again at once.
PRUNE_TARGET = 0.9
BYPASS_DIR = "llm-cache-bypass"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS entries (
    key TEXT PRIMARY KEY,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    last_used_at INTEGER NOT NULL,
    size INTEGER NOT NULL,
    body BLOB NOT NULL
);
CREATE INDEX IF NOT EXISTS entries_lru ON entries (last_used_at);
"""


def cache_path(home: Path) -> Path:
    return Path(home) / "cache" / "llm.db"


def cache_key(
    provider: str, model: str, body: dict[str, Any], identity: dict[str, Any] | None = None
) -> str:
    """The cache key of one request (see the module docstring)."""
    request = {k: v for k, v in body.items() if k not in NOT_IN_KEY}
    material = {
        "format": CACHE_FORMAT,
        "version": __version__,
        "provider": provider,
        "identity": identity or {},
        "model": model,
        "request": request,
    }
    text = json.dumps(
        material, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str
    )
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class LLMCache:
    """The SQLite store. Every method is blocking and thread safe; the ``a*`` variants run
    it in a thread. A broken cache never fails a call: errors are logged, a read misses."""

    def __init__(self, path: Path, max_bytes: int) -> None:
        self.path = Path(path)
        self.max_bytes = max(0, int(max_bytes))
        self._lock = threading.Lock()
        self._ready = False

    @classmethod
    def for_settings(cls, settings: Any) -> LLMCache:
        return cls(cache_path(settings.home), int(settings.llm_cache_max_mb) * 1024 * 1024)

    # --- connections -----------------------------------------------------------------

    def _create(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd = os.open(self.path, os.O_CREAT | os.O_RDWR, 0o600)
        os.close(fd)
        os.chmod(self.path, 0o600)
        conn = sqlite3.connect(self.path, timeout=30)
        try:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(_SCHEMA)
            conn.commit()
        finally:
            conn.close()
        for suffix in ("-wal", "-shm"):
            side = self.path.with_name(self.path.name + suffix)
            with contextlib.suppress(OSError):
                os.chmod(side, 0o600)

    @contextlib.contextmanager
    def _conn(self, *, create: bool) -> Iterator[sqlite3.Connection | None]:
        if self._ready and not self.path.exists():
            self._ready = False  # removed behind our back: create it again
        if not self._ready:
            with self._lock:
                if not self._ready:
                    if self.path.exists():
                        conn = sqlite3.connect(self.path, timeout=30)
                        try:
                            conn.executescript(_SCHEMA)
                        finally:
                            conn.close()
                        self._ready = True
                    elif create:
                        self._create()
                        self._ready = True
        if not self._ready:
            yield None
            return
        conn = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        try:
            conn.execute("PRAGMA busy_timeout=30000")
            yield conn
        finally:
            conn.close()

    # --- operations ------------------------------------------------------------------

    def get(self, key: str) -> bytes | None:
        try:
            with self._conn(create=False) as conn:
                if conn is None:
                    return None
                row = conn.execute("SELECT body FROM entries WHERE key = ?", (key,)).fetchone()
                if row is None:
                    return None
                conn.execute(
                    "UPDATE entries SET last_used_at = ? WHERE key = ?", (time.time_ns(), key)
                )
                return bytes(row[0])
        except (sqlite3.Error, OSError) as exc:
            logger.warning("LLM cache read failed (%s); calling the model", type(exc).__name__)
            return None

    def put(self, key: str, provider: str, model: str, body: bytes) -> bool:
        """Store *body*; False when it was not stored (larger than the cap, or an error)."""
        size = len(body)
        if size > self.max_bytes:
            return False
        try:
            with self._conn(create=True) as conn:
                assert conn is not None
                now = time.time_ns()
                conn.execute(
                    "INSERT OR REPLACE INTO entries "
                    "(key, provider, model, created_at, last_used_at, size, body) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (key, provider, model, now, now, size, body),
                )
                self._prune(conn)
            return True
        except (sqlite3.Error, OSError) as exc:
            logger.warning("LLM cache write failed (%s)", type(exc).__name__)
            return False

    def _prune(self, conn: sqlite3.Connection) -> int:
        total = conn.execute("SELECT COALESCE(SUM(size), 0) FROM entries").fetchone()[0]
        if total <= self.max_bytes:
            return 0
        target = int(self.max_bytes * PRUNE_TARGET)
        doomed: list[str] = []
        for key, size in conn.execute(
            "SELECT key, size FROM entries ORDER BY last_used_at ASC, created_at ASC"
        ):
            if total <= target:
                break
            doomed.append(key)
            total -= size
        conn.executemany("DELETE FROM entries WHERE key = ?", [(k,) for k in doomed])
        return len(doomed)

    def stats(self) -> tuple[int, int]:
        """(entries, bytes of stored answers); (0, 0) when there is no cache yet."""
        with self._conn(create=False) as conn:
            if conn is None:
                return 0, 0
            count, size = conn.execute(
                "SELECT COUNT(*), COALESCE(SUM(size), 0) FROM entries"
            ).fetchone()
            return int(count), int(size)

    def clear(self) -> tuple[int, int]:
        """Remove every entry; (entries, bytes) removed. The file is compacted."""
        with self._conn(create=False) as conn:
            if conn is None:
                return 0, 0
            count, size = conn.execute(
                "SELECT COUNT(*), COALESCE(SUM(size), 0) FROM entries"
            ).fetchone()
            conn.execute("DELETE FROM entries")
            conn.execute("VACUUM")
            return int(count), int(size)

    async def aget(self, key: str) -> bytes | None:
        return await asyncio.to_thread(self.get, key)

    async def aput(self, key: str, provider: str, model: str, body: bytes) -> bool:
        return await asyncio.to_thread(self.put, key, provider, model, body)


# --- the per-process bypass (`onto build --no-cache`) -----------------------------------


def _bypass_dir(home: Path) -> Path:
    return Path(home) / "run" / BYPASS_DIR


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def bypass_active(home: Path) -> bool:
    """True while a process that asked for no cache (:func:`no_cache_scope`) is alive.
    Markers of dead processes are removed."""
    folder = _bypass_dir(home)
    try:
        names = os.listdir(folder)
    except OSError:
        return False
    active = False
    for name in names:
        try:
            pid = int(name)
        except ValueError:
            continue
        if _alive(pid):
            active = True
        else:
            with contextlib.suppress(OSError):
                (folder / name).unlink()
    return active


@contextlib.contextmanager
def no_cache_scope(home: Path) -> Iterator[None]:
    """While inside, the router of this home neither reads nor writes the cache, for every
    caller (also the engine's own LLM calls during this build)."""
    folder = _bypass_dir(home)
    folder.mkdir(parents=True, exist_ok=True)
    marker = folder / str(os.getpid())
    marker.write_text(str(time.time()), encoding="utf-8")
    try:
        yield
    finally:
        with contextlib.suppress(OSError):
            marker.unlink()


# --- what may be stored -------------------------------------------------------------------


def passthrough_storable(payload: dict[str, Any], content: bytes) -> bool:
    """Whether a passthrough's 200 body is a complete, well-formed answer to *payload*.

    Blocking (schema validation runs in the worker): call it in a thread."""
    from ontology.web.providers.base import schema_problem
    from ontology.web.providers.openai_compat import ProviderError

    try:
        data = json.loads(content)
        choice = data["choices"][0]
        message = choice["message"]
    except (ValueError, KeyError, IndexError, TypeError):
        return False
    if not isinstance(message, dict) or choice.get("finish_reason") == "length":
        return False
    calls = message.get("tool_calls") or []
    tools = payload.get("tools") or []
    choice_mode = payload.get("tool_choice")
    if tools and (choice_mode == "required" or isinstance(choice_mode, dict)) and not calls:
        return False
    if tools and choice_mode is None and len(tools) == 1 and not calls:
        return False  # one tool, no choice: the structured-output-by-tool convention
    for call in calls:
        try:
            json.loads((call.get("function") or {}).get("arguments") or "")
        except (ValueError, AttributeError, TypeError):
            return False
    fmt = payload.get("response_format")
    if isinstance(fmt, dict) and fmt.get("type") in ("json_schema", "json_object") and not calls:
        try:  # strict: the caller's parser takes bare JSON only (no ``` fences)
            value = json.loads(str(message.get("content") or ""))
        except ValueError:
            return False
        if fmt["type"] == "json_object":
            return isinstance(value, dict)
        schema = (fmt.get("json_schema") or {}).get("schema")
        if isinstance(schema, dict):
            try:
                return schema_problem(value, schema) is None
            except ProviderError:
                return False
    return True
