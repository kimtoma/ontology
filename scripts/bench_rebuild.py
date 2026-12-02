# SPDX-License-Identifier: MIT
"""Measure what the LLM response cache saves on a rebuild.

    uv run python scripts/bench_rebuild.py                    # two `onto build` runs
    uv run python scripts/bench_rebuild.py -p demo --runs 3   # project, more runs
    uv run python scripts/bench_rebuild.py --cold             # first run with --no-cache
    uv run python scripts/bench_rebuild.py -- --source docs   # extra `onto build` args

Needs a running service (`uv run onto up`) with a configured chat provider and at least
one registered source: it really builds (model calls, a new revision per run). Never run
it against an instance you do not own.

For each run it prints the wall time, every step line the build logged (``[i/n] step:
outcome (Xs)`` in ``<home>/logs/jobs.log``) and the router calls of that run from
``<home>/logs/service.log`` (each call's line ends with ``cache=hit|miss|off|stream|replay``):
calls, hits, misses and the hit rate. ``--cold`` passes ``--no-cache`` to the first run,
so it asks the model for everything without touching the cache (the second run then
shows the cache filled by earlier builds, not by the first run); to measure from an empty
cache instead, run ``uv run onto tools clear-llm-cache`` first.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

STEP_RE = re.compile(r"\[(\d+)/(\d+)\] (\S+): (\w+) \(([\d.]+)s\)")
CALL_RE = re.compile(r"ontology\.providers: (\S+) (\S+): .*cache=(hit|miss|off|stream|replay)\b")


def read_from(path: Path, offset: int) -> str:
    """The text appended to *path* since byte *offset* ("" when it does not exist)."""
    try:
        with path.open("rb") as fh:
            fh.seek(offset)
            return fh.read().decode("utf-8", "replace")
    except OSError:
        return ""


def size(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


def parse_steps(text: str) -> list[tuple[str, str, float]]:
    """(step, outcome, seconds) of every step line, in log order."""
    return [(m[3], m[4], float(m[5])) for m in STEP_RE.finditer(text)]


def parse_calls(text: str) -> Counter[str]:
    """Router calls by cache state (``hit``/``miss``/``off``/``stream``)."""
    return Counter(m[3] for m in CALL_RE.finditer(text))


def summary(calls: Counter[str]) -> str:
    total = sum(calls.values())
    hits = calls.get("hit", 0)
    rate = f"{100 * hits / total:.0f}%" if total else "-"
    parts = ", ".join(f"{k} {calls[k]}" for k in ("hit", "miss", "off", "stream") if calls[k])
    return f"{total} router call(s) ({parts or 'none'}), hit rate {rate}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("-p", "--project", help="project slug (default: the default project)")
    parser.add_argument("--runs", type=int, default=2, help="builds to run (default 2)")
    parser.add_argument("--cold", action="store_true", help="first run with --no-cache")
    parser.add_argument("extra", nargs="*", help="extra `onto build` arguments (after --)")
    args = parser.parse_args(argv)

    from ontology.config import Settings

    settings = Settings.from_env()
    jobs_log = settings.logs_dir / "jobs.log"
    service_log = settings.logs_dir / "service.log"
    base = ["uv", "run", "onto", *(["-p", args.project] if args.project else []), "build"]
    results = []
    for run in range(1, args.runs + 1):
        cmd = [*base, *(["--no-cache"] if args.cold and run == 1 else []), *args.extra]
        jobs_at, service_at = size(jobs_log), size(service_log)
        print(f"== run {run}: {' '.join(cmd)}", flush=True)
        started = time.monotonic()
        code = subprocess.call(cmd)
        wall = time.monotonic() - started
        time.sleep(0.5)  # let the service flush its last log lines
        steps = parse_steps(read_from(jobs_log, jobs_at))
        calls = parse_calls(read_from(service_log, service_at))
        for name, outcome, seconds in steps:
            print(f"   {name:<28} {outcome:<10} {seconds:8.1f}s")
        print(f"   wall {wall:.1f}s, exit {code}; {summary(calls)}", flush=True)
        results.append((run, wall, code, calls))
    print("== summary")
    for run, wall, code, calls in results:
        print(f"   run {run}: {wall:8.1f}s  exit {code}  {summary(calls)}")
    return 0 if all(code == 0 for _, _, code, _ in results) else 1


if __name__ == "__main__":
    sys.exit(main())
