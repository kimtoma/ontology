# SPDX-License-Identifier: MIT
"""Record the model answers of a sample build for the one-click "Try with sample data".

    uv run onto up                                           # services + the chat provider
    uv run python scripts/record_sample_replay.py --set quickstart

Run it on an install you own, with the chat provider you want the answers from (`onto
provider status`). It really builds the sample: it creates a throw-away project
(``rec-<MMDDHHMM>``), loads the sample set into it, builds with ``--no-cache`` (every
call goes to the model) while the service router appends each good answer, normalised, to
a temporary JSONL file, then writes ``ontology/samples_data/llm_replay/<set>.jsonl.gz``
and removes the project's sources and databases (the project itself is archived).
The recorder is installation-wide: it records *all* router traffic while it runs (every
project's and user's calls, not only the throw-away build's). Run it on a single-user
install with no other traffic, and never on a shared one.
Takes about as long as one normal build of the set (about 10 minutes with the claude CLI).

Re-record whenever a prompt, schema or sample file changes: a changed request misses at
replay time and falls back to a live call. Check the result with
``uv run onto demo --fast --replace`` (the build log ends with how many calls were
replayed).
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from ontology.config import Settings
from ontology.engine.jobs import service_alive
from ontology.onboarding import SAMPLE_SETS, sample_sources
from ontology.web.providers import replay


def onto(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    cmd = [sys.executable, "-m", "ontology", *args]
    print("+ onto " + " ".join(args), flush=True)
    return subprocess.run(cmd, text=True, check=check)


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__.split("\n\n")[0],
        epilog="Records ALL router traffic while it runs: use a single-user install with "
        "no other traffic.",
    )
    parser.add_argument("--set", dest="set_name", default="quickstart", choices=SAMPLE_SETS)
    parser.add_argument("--keep-project", action="store_true", help="do not clean the project up")
    parser.add_argument("--out", type=Path, help="write the gzip here instead of the data dir")
    args = parser.parse_args()

    settings = Settings.from_env()
    if not service_alive(settings):
        print("the service is not running: `uv run onto up` first", file=sys.stderr)
        return 2
    sources = [s.name for s in sample_sources(settings, args.set_name)]
    slug = time.strftime("rec-%m%d%H%M", time.gmtime())
    dest = args.out or replay.replay_path(args.set_name)
    started = time.monotonic()
    onto("project", "create", slug)
    try:
        onto("-p", slug, "samples", "load", args.set_name)
        with tempfile.TemporaryDirectory() as tmp:
            raw = Path(tmp) / "recording.jsonl"
            with replay.record_scope(settings.home, raw):
                onto("-p", slug, "build", "--no-cache")
            if not raw.exists():
                print("nothing was recorded: did the build make model calls?", file=sys.stderr)
                return 1
            count = replay.write_store(raw, dest)
    finally:
        if not args.keep_project:
            # the documents source first: its alignments wrote synonyms onto the tables'
            # Terms, which removing the structured source first would refuse to clean up
            for name in reversed(sources):
                onto("-p", slug, "source", "rm", name, "--drop-db", check=False)
            onto("project", "archive", slug, check=False)
    print(f"wrote {count} recorded answers to {dest} in {time.monotonic() - started:.0f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
