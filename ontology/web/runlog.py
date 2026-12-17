# SPDX-License-Identifier: MIT
"""The per-run log, behind one abstraction with two implementations.

* **File** (SQLite store, the default): ``<home>/logs/runs/<run id>.log``, one line per
  record, flushed per line; readers tail it and use the byte offset after a line as its
  event id. Exactly what the service did before shared mode.
* **Store** (``ONTOLOGY_STORE=postgres``): rows ``run_logs(run_id, seq, ts, line)`` any node
  can read, so a stream opened on one node shows a run of another. The writer batches (every
  0.5 s or 50 lines) on a thread of its own, on its own pooled connection and never inside
  the store's write lock, and flushes when the run ends or aborts. The event id is ``seq``.
  Postgres text rejects NUL and invalid UTF-8: lines are cleaned first.
  Retention: when a run finishes the logs of the project's newest ``ONTOLOGY_RUN_LOG_KEEP``
  runs (default 50) are kept.

Writers take the lines the run's :class:`~ontology.web.runs._RunLogHandler` captured; readers
serve the SSE stream, ``onto runs logs`` and (through them) both clearance redactions, which
are made by the callers before they ask a reader for anything.
"""

from __future__ import annotations

import logging
import os
import threading
from pathlib import Path
from typing import Any, Protocol

from ontology.store.shared import clean_line

logger = logging.getLogger("ontology.web.runlog")

#: Flush a batch after this long or this many lines, whichever comes first.
FLUSH_EVERY_S = 0.5
FLUSH_LINES = 50
DEFAULT_KEEP = 50
#: The last row a store writer appends (after its final flush): a reader that has delivered
#: everything up to it knows no line of the run is still on its way. Never shown.
CLOSE_MARKER = "\x01log-closed"
#: How long a reader waits for the marker of a finished run whose writer died.
CLOSE_WAIT_S = 5.0


def keep_runs() -> int:
    """``ONTOLOGY_RUN_LOG_KEEP``: how many runs per project keep their logs (store logs)."""
    raw = os.environ.get("ONTOLOGY_RUN_LOG_KEEP", "").strip()
    try:
        value = int(raw) if raw else DEFAULT_KEEP
    except ValueError:
        return DEFAULT_KEEP
    return value if value >= 1 else DEFAULT_KEEP


class RunLogWriter(Protocol):
    def write(self, line: str) -> None: ...

    def close(self) -> None: ...


class RunLogReader(Protocol):
    #: has the writer said it wrote its last line? (a file is flushed per line: always)
    closed: bool

    def read(self, final: bool = False) -> list[tuple[int, bytes]]:
        """New ``(event id, line)`` pairs since the last call (*final*: also a trailing
        partial line)."""
        ...


# --- file ------------------------------------------------------------------------------


class FileRunLogWriter:
    """Append lines to a run's log file, flushed per line."""

    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._fh = path.open("a", encoding="utf-8")

    def write(self, line: str) -> None:
        self._fh.write(line + "\n")
        self._fh.flush()

    def close(self) -> None:
        self._fh.close()


class FileRunLogReader:
    """Tail a run's log file; an event id is the byte offset just after the line."""

    closed = True

    def __init__(self, path: Path, offset: int = 0) -> None:
        self.path = path
        self.offset = max(0, offset)
        self.partial = b""

    def read(self, final: bool = False) -> list[tuple[int, bytes]]:
        if not self.path.is_file():
            return []
        out: list[tuple[int, bytes]] = []
        with self.path.open("rb") as fh:
            fh.seek(self.offset)
            while True:
                data = fh.read(256 * 1024)
                if not data:
                    break
                pos = self.offset - len(self.partial)  # file offset where `partial` starts
                self.offset += len(data)
                lines = (self.partial + data).split(b"\n")
                self.partial = lines.pop()
                for raw in lines:  # id = file offset just after the line's newline
                    pos += len(raw) + 1
                    out.append((pos, raw))
                if not final:
                    break
        if final and self.partial:
            out.append((self.offset, self.partial))
            self.partial = b""
        return out


# --- store -----------------------------------------------------------------------------


class StoreRunLogWriter:
    """Batch lines into ``run_logs`` on a writer thread (its own connection, outside the
    store's write lock). A failed flush is retried at the next tick and logged; lines are
    never dropped while the run lives, and a last flush is attempted at :meth:`close`."""

    def __init__(self, store: Any, run_id: str, *, project_id: str | None = None) -> None:
        from ontology.store.db import now_iso

        self._now = now_iso
        self.store, self.run_id, self.project_id = store, run_id, project_id
        self._seq = store.last_log_seq(run_id)  # a resumed run continues its numbering
        self._buffer: list[tuple[int, str, str]] = []
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._discarded = False
        self._thread = threading.Thread(
            target=self._loop, name=f"ontology-runlog-{run_id}", daemon=True
        )
        self._thread.start()

    def write(self, line: str) -> None:
        with self._lock:
            self._seq += 1
            self._buffer.append((self._seq, self._now(), line))
            full = len(self._buffer) >= FLUSH_LINES
        if full:
            self._wake.set()

    def _flush(self) -> bool:
        with self._lock:
            if self._discarded:
                return True
            batch, self._buffer = self._buffer, []
        if not batch:
            return True
        try:
            self.store.append_run_logs(self.run_id, batch)
        except Exception as exc:  # noqa: BLE001 - logging must never break the run
            logger.warning(
                "writing %d log line(s) of run %s failed: %s", len(batch), self.run_id, exc
            )
            with self._lock:
                self._buffer = batch + self._buffer  # keep order: retried next tick
            return False
        return True

    def _loop(self) -> None:
        while not self._stop.is_set():
            self._wake.wait(FLUSH_EVERY_S)
            self._wake.clear()
            self._flush()

    def discard(self) -> None:
        """End without a last flush: the run was reaped or taken over, its unflushed lines
        are not this process's to write (another owner's log of the same run continues)."""
        with self._lock:
            self._discarded = True
            self._buffer = []
        self._stop.set()
        self._wake.set()
        self._thread.join(timeout=10)

    def close(self) -> None:
        self._stop.set()
        self._wake.set()
        self._thread.join(timeout=10)
        for _ in range(3):  # the run ended or aborted: one last flush
            if self._flush():
                break
        else:
            logger.error("the last log lines of run %s could not be written", self.run_id)
            self._prune()
            return
        with self._lock:
            self._seq += 1
            marker = (self._seq, self._now(), CLOSE_MARKER)
        try:
            self.store.append_run_logs(self.run_id, [marker])
        except Exception as exc:  # noqa: BLE001 - a reader times out instead
            logger.warning("closing the log of run %s failed: %s", self.run_id, exc)
        self._prune()

    def _prune(self) -> None:
        try:
            if self.project_id:
                self.store.prune_run_logs(self.project_id, keep_runs())
        except Exception as exc:  # noqa: BLE001 - retention is housekeeping
            logger.warning("pruning run logs failed: %s", exc)


class StoreRunLogReader:
    """Read ``run_logs`` rows of a run in order; an event id is the row's ``seq``."""

    def __init__(self, store: Any, run_id: str, after: int = 0) -> None:
        self.store, self.run_id, self.after = store, run_id, max(0, after)
        self.closed = False

    # a marker is followed by more lines when the run was resumed: only a marker that is the
    # last row read counts

    def read(self, final: bool = False) -> list[tuple[int, bytes]]:
        out: list[tuple[int, bytes]] = []
        while True:
            rows = self.store.read_run_logs(self.run_id, self.after, 1000)
            for seq, line in rows:
                self.after = seq
                if line == CLOSE_MARKER:
                    self.closed = True
                    continue
                self.closed = False
                out.append((seq, line.encode("utf-8")))
            if len(rows) < 1000:
                return out


def open_reader(settings: Any, store: Any, run_id: str, after: int = 0) -> RunLogReader:
    """The reader of the active implementation (*store*: the root store)."""
    if getattr(store, "shared", False):
        return StoreRunLogReader(store, run_id, after)
    from ontology.web.runs import run_log_path

    return FileRunLogReader(run_log_path(settings, run_id), after)


def open_writer(
    settings: Any, store: Any, run_id: str, project_id: str | None = None
) -> RunLogWriter:
    """The writer of the active implementation."""
    if getattr(store, "shared", False):
        return StoreRunLogWriter(store, run_id, project_id=project_id)
    from ontology.web.runs import run_log_path

    return FileRunLogWriter(run_log_path(settings, run_id))


def clean(line: str) -> str:
    """A line as the store implementation keeps it (NUL removed, valid UTF-8)."""
    return clean_line(line)
