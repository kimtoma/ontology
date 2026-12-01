# SPDX-License-Identifier: MIT
"""Ship gate of the claim check: run `verify_claim` over labelled claims on a built project.

    uv run python scripts/eval_verify.py --project hanbit
    uv run python scripts/eval_verify.py -p hanbit --limit 5 --json /tmp/verify-eval.json

Needs a running service (`uv run onto up`) with a configured chat provider and a built
hanbit sample project (`uv run onto demo --set hanbit`): every claim whose retrieval finds
evidence makes one real model call (served from the LLM response cache on a repeat). Never
point it at an installation you do not own. Nothing is written to the project.

The claims are ``tests/fixtures/verify_eval_hanbit.json`` (``claim``, ``expected``, ``note``;
expected is supported, contradicted or not_found). It prints accuracy, the precision and
recall of ``supported`` and the number of fabricated citations (a cited quote or document
hash that is not in the project's served snapshot), and exits 1 when the precision of
``supported`` is below 0.9 (also when nothing was judged supported) or any citation is
fabricated; exit 2 for bad arguments.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

FIXTURE = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "verify_eval_hanbit.json"
MIN_PRECISION = 0.9
EXPECTED = ("supported", "contradicted", "not_found")


def load_claims(path: Path = FIXTURE) -> list[dict[str, str]]:
    claims = json.loads(path.read_text("utf-8"))
    for c in claims:
        if c.get("expected") not in EXPECTED or not str(c.get("claim", "")).strip():
            raise ValueError(f"bad claim entry: {str(c)[:120]}")
    return claims


def fabricated(citations: list[dict[str, Any]], model: Any) -> list[dict[str, Any]]:
    """The citations whose quote is not a stored evidence quote (compared as the check
    shows it: whitespace collapsed, at most 600 characters) or whose document hash is not
    one of the snapshot's documents."""
    quotes: dict[str, set[str]] = {}
    for ev in model.evidence.values():
        doc = model.documents.get(ev.document)
        quotes.setdefault(" ".join(ev.quote.split())[:600], set()).add(doc.sha256 if doc else "")
    return [c for c in citations if c.get("sha256") not in quotes.get(c.get("quote"), set())]


def score(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Metrics of *rows* (each: expected, verdict, fabricated count)."""
    total = len(rows)
    correct = sum(1 for r in rows if r["verdict"] == r["expected"])
    said = [r for r in rows if r["verdict"] == "supported"]
    right = [r for r in said if r["expected"] == "supported"]
    wanted = [r for r in rows if r["expected"] == "supported"]
    return {
        "total": total,
        "accuracy": correct / total if total else 0.0,
        "supported_said": len(said),
        "supported_precision": len(right) / len(said) if said else 0.0,
        "supported_recall": len(right) / len(wanted) if wanted else 0.0,
        "fabricated_citations": sum(r["fabricated"] for r in rows),
        "model_calls": sum(1 for r in rows if r.get("model_called")),
    }


def passed(metrics: dict[str, Any]) -> bool:
    return metrics["supported_precision"] >= MIN_PRECISION and metrics["fabricated_citations"] == 0


def run(project: str, claims: list[dict[str, str]]) -> list[dict[str, Any]]:
    from ontology.config import Settings
    from ontology.web.api import Api
    from ontology.web.verify_api import verify_claim

    api = Api(Settings.from_env())
    view = api.store.project(project)
    rows = []
    for i, c in enumerate(claims, 1):
        found = verify_claim(api, view, c["claim"])
        _, model = api.snapshot(found["revision"], project=view)
        bad = fabricated(found["citations"], model)
        rows.append(
            {
                **c,
                "verdict": found["verdict"],
                "reason": found.get("reason"),
                "citations": [x["id"] for x in found["citations"]],
                "fabricated": len(bad),
                "model_called": found["model_called"],
            }
        )
        mark = "ok " if found["verdict"] == c["expected"] else "BAD"
        print(
            f"[{i:>2}/{len(claims)}] {mark} expected={c['expected']:<12} "
            f"got={found['verdict']:<12} {found.get('reason') or '':<22} {c['claim'][:50]}"
        )
    return rows


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--project", "-p", required=True, help="slug of the built hanbit project")
    ap.add_argument("--fixture", type=Path, default=FIXTURE)
    ap.add_argument("--limit", type=int, default=0, help="only the first N claims")
    ap.add_argument("--json", type=Path, help="write the rows and metrics here")
    args = ap.parse_args(argv)
    try:
        claims = load_claims(args.fixture)
    except (OSError, ValueError) as exc:
        print(f"cannot read the claims: {exc}", file=sys.stderr)
        return 2
    if args.limit > 0:
        claims = claims[: args.limit]
    rows = run(args.project, claims)
    m = score(rows)
    print(
        f"\naccuracy {m['accuracy']:.2%} ({m['total']} claims)  "
        f"precision(supported) {m['supported_precision']:.2%} of {m['supported_said']} said  "
        f"recall(supported) {m['supported_recall']:.2%}  "
        f"fabricated citations {m['fabricated_citations']}  model calls {m['model_calls']}"
    )
    if args.json:
        args.json.write_text(
            json.dumps({"metrics": m, "rows": rows}, ensure_ascii=False, indent=2), "utf-8"
        )
    if not passed(m):
        print(
            f"FAIL: precision(supported) must be >= {MIN_PRECISION} with no fabricated citation",
            file=sys.stderr,
        )
        return 1
    print("PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
