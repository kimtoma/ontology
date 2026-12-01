# SPDX-License-Identifier: MIT
"""The snapshot quality checks (ontology/ontology/quality.py)."""

from __future__ import annotations

from ontology.ontology.model import (
    MergedOntology,
    OAxiom,
    OClass,
    OEvidence,
    OIndividual,
    OMerge,
    OProperty,
)
from ontology.ontology.quality import quality, substance


def doc(local, label, kind="entity", definition="", evidence=()):
    return OClass(
        local=local,
        label=label,
        source="document",
        kind=kind,
        definitions=[definition] if definition else [],
        derived_from=list(evidence),
        documents_source="glossary",
    )


def checks(model):
    return {c["id"]: c for c in quality(model)["checks"]}


def test_substance_drops_the_importers_locating_sentences():
    assert substance("Column bid_rate of dataset bids, datatype Decimal.") == ""
    assert substance("Node type AllocationChoice: 자원 배정.") == "자원 배정."
    assert substance("입찰 실적. Source: db.bids. Primary key: id.") == "입찰 실적."
    assert substance("Glossary term 투찰률.") == ""
    assert (
        substance("투찰 금액을 예정 가격으로 나눈 비율.") == "투찰 금액을 예정 가격으로 나눈 비율."
    )


def model_without_data():
    m = MergedOntology(name="t", base="http://x/", documents_sources=["glossary"])
    m.evidence["ev-1"] = OEvidence("ev-1", "doc-1", "q", None, True)
    m.evidence["ev-2"] = OEvidence("ev-2", "doc-1", "q", None, False)
    for c in (
        doc("c-rate", "투찰률", "metric", "투찰 금액을 예정 가격으로 나눈 비율(%).", ["ev-1"]),
        doc(
            "c-price", "예정 가격", definition="발주처가 정해 둔 계약 기준 금액.", evidence=["ev-1"]
        ),
        doc("c-alone", "실주", definition="Glossary term 실주.", evidence=["ev-2"]),
        doc("c-table", "입찰", definition="입찰 한 건의 기록입니다. Source: db.bids."),
        doc("c-col", "투찰 금액", "attribute", "Column amount of dataset bids."),
        doc("c-loose", "상태", "attribute", "진행 상태를 나타내는 코드 값."),
    ):
        m.classes[c.local] = c
    m.individuals["c-rule"] = OIndividual("c-rule", "하한 규칙", "BusinessRule", "rule", "")
    m.properties["p1"] = OProperty("p1", "object", "related_to", "c-rate", "c-price", "document")
    m.properties["p2"] = OProperty(
        "p2", "datatype", "투찰 금액", "c-table", "LITERAL", "document", value_concept="c-col"
    )
    m.properties["v"] = OProperty("v", "object", "related_to", "c-alone", "c-rule", "vocabulary")
    return m


def test_checks_without_structured_data():
    found = checks(model_without_data())
    assert list(found) == ["connected", "defined", "evidenced"]
    connected = found["connected"]
    assert (connected["passed"], connected["total"]) == (3, 7)
    assert {i["label"] for i in connected["items"]} == {"실주", "입찰", "상태", "하한 규칙"}
    assert {i["label"] for i in found["defined"]["items"]} == {"실주", "투찰 금액", "하한 규칙"}
    assert found["evidenced"]["passed"] == 2
    assert found["evidenced"]["share"] == round(2 / 7, 4)
    assert connected["items"][0].keys() == {"id", "label", "kind", "source"}


def test_grounded_counts_folds_and_accepted_axioms_only():
    m = model_without_data()
    m.structured_sources = ["sales"]
    m.classes["term-bid"] = OClass("term-bid", "Bid", "structured", structured_source="sales")
    m.classes["term-x"] = OClass(
        "term-x", "X", "structured", comment="A real description of X.", structured_source="sales"
    )
    m.fallback_terms = ["Bid"]
    m.merges.append(OMerge("c-table", "입찰", "entity", "term-bid", 0.9))
    m.merges.append(
        OMerge("c-gone", "입찰 건", "entity", "term-bid", 0.9, documents_source="glossary")
    )
    m.axioms.append(OAxiom("c-rate", "related", "term-x", "alignment", accepted=True))
    m.axioms.append(OAxiom("c-price", "related", "term-x", "alignment", accepted=False))
    found = checks(m)
    grounded = found["grounded"]
    # the column concepts and the Terms themselves are not asked
    assert (grounded["passed"], grounded["total"]) == (3, 6)
    assert {i["label"] for i in grounded["items"]} == {"예정 가격", "실주", "하한 규칙"}
    assert "Bid" in {i["label"] for i in found["defined"]["items"]}
    assert "X" not in {i["label"] for i in found["defined"]["items"]}
    assert "입찰" not in {i["label"] for i in found["connected"]["items"]}
    assert found["evidenced"]["total"] == 7


def test_an_empty_model_has_no_shares():
    found = quality(MergedOntology(name="t", base="http://x/"))
    assert found["concepts"] == 0
    assert all(c["share"] is None for c in found["checks"])
