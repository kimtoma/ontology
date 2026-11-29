# SPDX-License-Identifier: MIT
"""CrossHair over the contract-style targets in ``crosshair_targets.py`` (invariants 1
and 10). Slow (~40 s), so only with ``ONTOLOGY_CROSSHAIR=1``."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
COMMAND = [
    sys.executable,
    "-m",
    "crosshair",
    "check",
    "--analysis_kind=asserts",
    "--per_condition_timeout=20",
    "--per_path_timeout=2",
    "tests/property/crosshair_targets.py",
]


@pytest.mark.skipif(
    os.environ.get("ONTOLOGY_CROSSHAIR") != "1", reason="set ONTOLOGY_CROSSHAIR=1 to run CrossHair"
)
def test_crosshair_finds_no_counterexample():
    proc = subprocess.run(COMMAND, cwd=ROOT, capture_output=True, text=True, timeout=600)
    assert proc.returncode == 0, proc.stdout + proc.stderr
