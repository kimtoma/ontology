# SPDX-License-Identifier: MIT
"""Recorded model answers for the one-click sample build, and the recorder that makes them.

A build is almost entirely LLM calls, and every one of them (Ontology's own and the
engine's) passes the ``/v1`` router. A *replay store* is a shipped, read-only file per
sample set (``ontology/samples_data/llm_replay/<set>.jsonl.gz``): normalised request key
-> the answer a real model gave. While a **sample build** runs (:func:`replay_scope`),
the router, on a miss in the normal cache, looks the request up here; a hit answers
without a model call. A miss is a normal live call, so a stale or absent file only makes
the build slower, never wrong. Replayed answers are never written to the normal cache
(a later rebuild must ask the user's own provider).

* **Key**: sha256 of the canonical JSON of the request body without the fields that never
  change an answer (:data:`~ontology.web.providers.cache.NOT_IN_KEY`). It names no package
  version, provider, model or endpoint: one file serves every provider. Random per-run
  values are normalised first: UUIDs (engine Term ids, ...) become ``<id1>``, ``<id2>``...
  in order of appearance and ``ontology_src_<project slug>__`` database prefixes become
  ``<dbp1>``; the stored answer uses the same placeholders and gets the *replayed*
  request's own values back. A changed prompt or schema changes the body, so it misses.
* **What is stored**: the answer text (and tool calls, if any), provider-neutral, so a CLI
  provider and an OpenAI-compatible passthrough both replay it in the shape they expect.
* **Scope**: a ``<home>/run/llm-replay/<pid>`` marker (like the no-cache bypass), so it
  reaches the engine's calls and works across processes. The marker is written once and
  decides activity (live pid, younger than :data:`MAX_MARKER_AGE_S`); the counters
  (``replayed n of m``) live in a separate ``<pid>.stats`` file that the counting path
  writes only while the marker exists and that never decides anything, so a late count
  cannot bring a removed scope back. Outside the scope nothing is replayed.
* **Recorder**: ``ONTOLOGY_LLM_RECORD=<file>`` or a :func:`record_scope` marker makes the
  router append every good answer of any call (cache hits included) to a JSONL file;
  ``scripts/record_sample_replay.py`` drives it and writes the gzip.
"""

from __future__ import annotations

import contextlib
import gzip
import json
import logging
import os
import re
import tempfile
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ontology.web.providers.cache import NOT_IN_KEY, _alive

logger = logging.getLogger("ontology.providers")

REPLAY_FORMAT = 1
RECORD_ENV = "ONTOLOGY_LLM_RECORD"
SCOPE_DIR = "llm-replay"
RECORD_DIR = "llm-record"
#: A scope or record marker older than this is stale (a killed process whose pid was
#: reused) and ignored: a sample build takes minutes.
MAX_MARKER_AGE_S = 6 * 3600
DATA_DIR = Path(__file__).resolve().parents[2] / "samples_data" / "llm_replay"

_UUID = r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
#: ``ontology_src_`` and, for a project other than the default, its slug up to ``__``.
_DBPREFIX = r"ontology_src_(?:[a-z0-9_]*?__)?"
_TOKEN = re.compile(f"(?P<uuid>{_UUID})|(?P<db>{_DBPREFIX})")
_PLACEHOLDER = re.compile(r"<(?:id|dbp)\d+>")

_lock = threading.Lock()


def replay_path(set_name: str) -> Path:
    return DATA_DIR / f"{set_name}.jsonl.gz"


# --- normalisation ------------------------------------------------------------------------


def _placeholders(text: str, seen: dict[str, str] | None = None) -> tuple[str, dict[str, str]]:
    """*text* with its UUIDs and database prefixes replaced by placeholders, and the map
    placeholder -> original. With *seen* (original -> placeholder, from the request) only
    those originals are replaced, so an answer reuses its request's placeholders."""
    known: dict[str, str] = dict(seen or {})
    originals: dict[str, str] = {}
    counts = {"id": 0, "dbp": 0}

    def sub(match: re.Match[str]) -> str:
        kind = "id" if match.group("uuid") else "dbp"
        raw = match.group(0)
        norm = raw.lower() if kind == "id" else raw
        if norm not in known:
            if seen is not None:
                return raw
            counts[kind] += 1
            known[norm] = f"<{kind}{counts[kind]}>"
            originals[known[norm]] = raw
        return known[norm]

    out = _TOKEN.sub(sub, text)
    if seen is not None:
        originals = {v: k for k, v in seen.items()}
    return out, originals


def _canonical(body: dict[str, Any]) -> str:
    request = {k: v for k, v in body.items() if k not in NOT_IN_KEY}
    return json.dumps(
        request, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str
    )


@dataclass
class Normalised:
    key: str
    #: placeholder -> the value this request carried
    originals: dict[str, str]

    def _forward(self) -> dict[str, str]:
        return {(v.lower() if k.startswith("<id") else v): k for k, v in self.originals.items()}

    def to_placeholders(self, text: str) -> str:
        return _placeholders(text, self._forward())[0]

    def restore(self, text: str) -> str:
        return _PLACEHOLDER.sub(lambda m: self.originals.get(m.group(0), m.group(0)), text)


def normalise(body: dict[str, Any]) -> Normalised:
    """The replay key of a request body and the placeholder map of its random values."""
    import hashlib

    text, originals = _placeholders(_canonical(body))
    return Normalised(hashlib.sha256(text.encode("utf-8")).hexdigest(), originals)


# --- the store ------------------------------------------------------------------------------


@dataclass(frozen=True)
class Answer:
    """A recorded answer, provider-neutral and already carrying placeholders."""

    content: str
    tool_calls: tuple[Any, ...] = ()

    def restored(self, norm: Normalised) -> Answer:
        calls = json.loads(norm.restore(json.dumps(list(self.tool_calls), ensure_ascii=False)))
        return Answer(norm.restore(self.content), tuple(calls))


class ReplayStore:
    def __init__(self, entries: dict[str, Answer]) -> None:
        self.entries = entries

    def __len__(self) -> int:
        return len(self.entries)

    def get(self, key: str) -> Answer | None:
        return self.entries.get(key)

    @classmethod
    def load(cls, path: Path) -> ReplayStore:
        entries: dict[str, Answer] = {}
        try:
            with gzip.open(path, "rt", encoding="utf-8") as fh:
                for line in fh:
                    try:
                        row = json.loads(line)
                        entries[str(row["k"])] = Answer(str(row["c"]), tuple(row.get("tc") or ()))
                    except (ValueError, KeyError, TypeError):
                        continue
        except (OSError, EOFError, gzip.BadGzipFile):
            return cls({})
        return cls(entries)


_stores: dict[tuple[str, int], ReplayStore] = {}


def store_for(set_name: str) -> ReplayStore:
    """The replay store of a sample set (empty when the file is absent); cached per file
    version."""
    path = replay_path(set_name)
    try:
        stamp = (str(path), path.stat().st_mtime_ns)
    except OSError:
        return ReplayStore({})
    with _lock:
        found = _stores.get(stamp)
        if found is None:
            found = _stores[stamp] = ReplayStore.load(path)
        return found


# --- the replay scope (marker + counters) ----------------------------------------------------


def _dir(home: Path, name: str) -> Path:
    return Path(home) / "run" / name


def _write_marker(path: Path, data: dict[str, Any]) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(data, fh)
    os.replace(tmp, path)


@dataclass(frozen=True)
class Scope:
    marker: Path
    set_name: str


def stats_path(marker: Path) -> Path:
    return marker.with_name(marker.name + ".stats")


def _stale(started: float) -> bool:
    return time.time() - started > MAX_MARKER_AGE_S


def active_scope(home: Path) -> Scope | None:
    """The replay scope of a live process (markers of dead or stale ones are removed, and
    so are stats files left without a marker)."""
    folder = _dir(home, SCOPE_DIR)
    try:
        names = os.listdir(folder)
    except OSError:
        return None
    found = None
    for name in names:
        try:
            pid = int(name)
        except ValueError:
            if name.endswith(".stats") and name[:-6] not in names:
                with contextlib.suppress(OSError):
                    (folder / name).unlink()
            continue
        marker = folder / name
        if not _alive(pid):
            with contextlib.suppress(OSError):
                marker.unlink()
            continue
        try:
            data = json.loads(marker.read_text("utf-8"))
            started = float(data.get("started") or marker.stat().st_mtime)
            if _stale(started):
                with contextlib.suppress(OSError):
                    marker.unlink()
                continue
            found = found or Scope(marker, str(data["set"]))
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return found


@dataclass
class ReplayStats:
    replayed: int = 0
    total: int = 0

    def line(self) -> str:
        return f"replayed: {self.replayed}/{self.total} model calls from recorded answers"


def read_stats(marker: Path) -> ReplayStats:
    try:
        data = json.loads(stats_path(marker).read_text("utf-8"))
        return ReplayStats(int(data.get("replayed", 0)), int(data.get("total", 0)))
    except (OSError, ValueError, TypeError):
        return ReplayStats()


@contextlib.contextmanager
def replay_scope(home: Path, set_name: str) -> Iterator[ReplayStats]:
    """While inside, the router of this home answers requests from the recorded answers of
    *set_name* (misses are live calls). Yields the stats object, filled on exit."""
    folder = _dir(home, SCOPE_DIR)
    folder.mkdir(parents=True, exist_ok=True)
    marker = folder / str(os.getpid())
    _write_marker(stats_path(marker), {"replayed": 0, "total": 0})
    _write_marker(marker, {"set": set_name, "started": time.time()})
    stats = ReplayStats()
    try:
        yield stats
    finally:
        final = read_stats(marker)
        stats.replayed, stats.total = final.replayed, final.total
        with contextlib.suppress(OSError):
            marker.unlink()
        with contextlib.suppress(OSError):
            stats_path(marker).unlink()
        logger.info("sample build %s", stats.line())


def _count(scope: Scope, *, hit: bool) -> None:
    """Count one call in the scope's stats file. Never touches the marker, and does nothing
    once the marker is gone (the scope ended)."""
    with _lock:
        try:
            if not scope.marker.exists():
                return
            path = stats_path(scope.marker)
            try:
                data = json.loads(path.read_text("utf-8"))
            except FileNotFoundError:
                data = {}
            data["total"] = int(data.get("total", 0)) + 1
            data["replayed"] = int(data.get("replayed", 0)) + (1 if hit else 0)
            _write_marker(path, data)
        except (OSError, ValueError, TypeError):
            pass


DEBUG_ENV = "ONTOLOGY_LLM_REPLAY_DEBUG"


def debug_dump(body: dict[str, Any]) -> None:
    """With ``ONTOLOGY_LLM_REPLAY_DEBUG=<dir>``: append the normalised request text of every
    router call to ``<dir>/calls.jsonl`` (key + text), to diff two builds' requests. It holds
    prompts and data: a debugging aid, never on by default."""
    target = os.environ.get(DEBUG_ENV, "").strip()
    if not target:
        return
    try:
        text, _ = _placeholders(_canonical(body))
        norm = normalise(body)
        Path(target).mkdir(parents=True, exist_ok=True)
        with _lock, open(Path(target) / "calls.jsonl", "a", encoding="utf-8") as fh:
            fh.write(
                json.dumps({"t": time.time(), "k": norm.key, "x": text}, ensure_ascii=False) + "\n"
            )
    except Exception as exc:  # noqa: BLE001
        logger.warning("replay debug dump failed (%s)", type(exc).__name__)


def lookup(home: Path, body: dict[str, Any]) -> Answer | None:
    """The recorded answer to *body* during a sample build (placeholders restored), else
    None. Does not count: the router calls :func:`count_call` once it knows whether the
    answer was really served. Never raises."""
    try:
        scope = active_scope(home)
        if scope is None:
            return None
        norm = normalise(body)
        found = store_for(scope.set_name).get(norm.key)
        return found.restored(norm) if found is not None else None
    except Exception as exc:  # noqa: BLE001 - a replay problem is a miss, never a failure
        logger.warning("replay lookup failed (%s); calling the model", type(exc).__name__)
        return None


def count_call(home: Path, *, hit: bool) -> None:
    """Count one router call of the running sample build (no-op outside a scope); *hit*
    only when a recorded answer was actually served. Never raises."""
    try:
        scope = active_scope(home)
        if scope is not None:
            _count(scope, hit=hit)
    except Exception as exc:  # noqa: BLE001
        logger.warning("replay count failed (%s)", type(exc).__name__)


# --- the recorder ---------------------------------------------------------------------------


@contextlib.contextmanager
def record_scope(home: Path, path: Path) -> Iterator[Path]:
    """While inside (and this process lives) the router appends every good answer to *path*."""
    folder = _dir(home, RECORD_DIR)
    folder.mkdir(parents=True, exist_ok=True)
    marker = folder / str(os.getpid())
    marker.write_text(str(Path(path).resolve()), encoding="utf-8")
    try:
        yield Path(path)
    finally:
        with contextlib.suppress(OSError):
            marker.unlink()


def recording_target(home: Path) -> Path | None:
    env = os.environ.get(RECORD_ENV, "").strip()
    if env:
        return Path(env)
    folder = _dir(home, RECORD_DIR)
    try:
        names = os.listdir(folder)
    except OSError:
        return None
    for name in names:
        try:
            pid = int(name)
        except ValueError:
            continue
        marker = folder / name
        try:
            stale = _stale(marker.stat().st_mtime)
        except OSError:
            continue
        if not _alive(pid) or stale:
            with contextlib.suppress(OSError):
                marker.unlink()
            continue
        with contextlib.suppress(OSError):
            return Path(marker.read_text("utf-8").strip())
    return None


_warned_target = ""


def record(
    home: Path,
    body: dict[str, Any],
    content: str,
    tool_calls: list[Any] | None = None,
) -> bool:
    """Append the answer to *body* (normalised) to the recording file, if one is active.
    Never raises."""
    try:
        target = recording_target(home)
        if target is None:
            return False
        if not target.parent.is_dir():
            # a stale marker (killed recorder, reused pid) must not recreate the directory
            # and write prompts to disk: only a recorder that made the folder records
            global _warned_target
            if _warned_target != str(target):
                _warned_target = str(target)
                logger.warning("recording skipped: the target folder does not exist")
            return False
        norm = normalise(body)
        row = {
            "k": norm.key,
            "c": norm.to_placeholders(content),
            "tc": json.loads(
                norm.to_placeholders(json.dumps(tool_calls or [], ensure_ascii=False))
            ),
        }
        with _lock:
            fd = os.open(target, os.O_CREAT | os.O_WRONLY | os.O_APPEND, 0o600)
            with os.fdopen(fd, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("recording an answer failed (%s)", type(exc).__name__)
        return False


def write_store(source: Path, dest: Path) -> int:
    """Gzip the recording *source* into *dest*, one row per key (the last wins); returns
    the number of rows."""
    rows: dict[str, str] = {}
    for line in Path(source).read_text("utf-8").splitlines():
        try:
            rows[str(json.loads(line)["k"])] = line
        except (ValueError, KeyError, TypeError):
            continue
    dest.parent.mkdir(parents=True, exist_ok=True)
    with gzip.GzipFile(dest, "wb", mtime=0) as fh:  # mtime 0: byte-identical re-runs
        fh.write(("\n".join(rows.values()) + "\n").encode("utf-8"))
    return len(rows)
