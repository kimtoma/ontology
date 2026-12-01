# SPDX-License-Identifier: MIT
"""Concept trust status (``ontology/ontology/trust.py``): derived from the snapshot model
and the review decisions, nothing else."""

from __future__ import annotations

from ontology.ontology import model as merged
from ontology.ontology import trust
from ontology.store.decisions import Decision


def _model() -> merged.MergedOntology:
    m = merged.MergedOntology(name="w", base="http://x/#")
    m.documents["doc-1"] = merged.ODocument("doc-1", "Policy", "ab" * 32, "p/policy.md", "docs")
    m.evidence["ev-ok"] = merged.OEvidence("ev-ok", "doc-1", "quote one", 2, True)
    m.evidence["ev-ok2"] = merged.OEvidence("ev-ok2", "doc-1", "quote two", None, True)
    m.evidence["ev-bad"] = merged.OEvidence("ev-bad", "doc-1", "paraphrase", None, False)
    m.classes["term-t"] = merged.OClass(
        "term-t", "Contracts", "structured", derived_from=["ev-bad"]
    )
    m.classes["concept-good"] = merged.OClass(
        "concept-good", "Good", "document", derived_from=["ev-ok", "ev-ok2"]
    )
    m.classes["concept-mixed"] = merged.OClass(
        "concept-mixed", "Mixed", "document", derived_from=["ev-ok", "ev-bad"]
    )
    m.classes["concept-bare"] = merged.OClass("concept-bare", "Bare", "document")
    m.individuals["concept-rule"] = merged.OIndividual(
        "concept-rule", "Rule", "BusinessRule", "rule", derived_from=["ev-ok"]
    )
    m.merges = [merged.OMerge("concept-fold", "Fold", "entity", "term-t", 0.9, ["ev-ok"])]
    return m


def test_status_by_origin_and_evidence():
    m = _model()
    status = {
        k: trust.concept_status(m, k)
        for k in (
            "term-t",
            "concept-good",
            "concept-mixed",
            "concept-bare",
            "concept-rule",
            "concept-fold",
        )
    }
    assert status == {
        "term-t": "table",  # even though its own evidence is unverified
        "concept-good": "model_verified",
        "concept-mixed": "model_unverified",  # one quote did not verify
        "concept-bare": "model_unverified",  # no evidence at all
        "concept-rule": "model_verified",  # individuals and folded concepts too
        "concept-fold": "model_verified",
    }
    assert set(status.values()) <= set(trust.STATUSES)
    assert trust.concept_status(m, "concept-missing") == "model_unverified"


def test_confirmed_needs_an_applied_human_decision_not_later_than_the_served_revision():
    m = _model()

    def dec(kind, decision, key, applied):
        return Decision(kind, key, decision, applied_revision=applied)

    rows = [
        dec("alignment", "accept", "mixed", 2),
        dec("concept", "acknowledge", "bare", 3),
        dec("alignment", "reject", "good", 1),  # a rejection confirms nothing
        dec("alias", "accept", "rule", 1),  # an alias decision is not about the concept
        dec("definition", "accept", "rule", None),  # pending
    ]
    assert trust.confirmed_locals(rows, 1) == frozenset()
    assert trust.confirmed_locals(rows, 2) == {"concept-mixed"}
    confirmed = trust.confirmed_locals(rows, 3)
    assert confirmed == {"concept-mixed", "concept-bare"}
    assert trust.confirmed_locals(rows, None) == frozenset()
    assert trust.concept_status(m, "concept-mixed", confirmed) == "confirmed"
    assert trust.concept_status(m, "concept-bare", confirmed) == "confirmed"
    assert trust.concept_status(m, "concept-good", confirmed) == "model_verified"
    # a Term stays a table, whatever a person decided
    assert trust.concept_status(m, "term-t", frozenset({"term-t"})) == "table"


def test_evidence_entries_carry_the_document_fingerprint():
    m = _model()
    entries = trust.evidence_entries(m, "concept-mixed")
    assert entries == [
        {
            "quote": "quote one",
            "verified": True,
            "page": 2,
            "document": "Policy",
            "path": "p/policy.md",
            "sha256": "ab" * 32,
        },
        {
            "quote": "paraphrase",
            "verified": False,
            "page": None,
            "document": "Policy",
            "path": "p/policy.md",
            "sha256": "ab" * 32,
        },
    ]
    assert trust.evidence_entries(m, "concept-bare") == []
    assert [e["quote"] for e in trust.evidence_entries(m, "concept-fold")] == ["quote one"]
