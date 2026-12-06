# SPDX-License-Identifier: MIT
"""The committed web bundle is complete in git: an ignore rule once hid new asset files."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "ontology" / "web" / "static" / "dist"


def test_every_bundle_file_on_disk_is_tracked_by_git():
    if shutil.which("git") is None or not (ROOT / ".git").exists():
        pytest.skip("not a git checkout")
    tracked = set(
        subprocess.run(
            ["git", "ls-files", "ontology/web/static/dist"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.split()
    )
    on_disk = {str(p.relative_to(ROOT)) for p in DIST.rglob("*") if p.is_file()}
    assert on_disk - tracked == set()
    html = (DIST / "index.html").read_text(encoding="utf-8")
    for asset in re.findall(r"assets/[\w.-]+\.(?:js|css)", html):
        assert f"ontology/web/static/dist/{asset}" in tracked
