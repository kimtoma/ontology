# SPDX-License-Identifier: MIT
"""Imported concepts that name each other are linked without a model call."""

from __future__ import annotations

from ontology.config import Settings
from ontology.engine import extract as ex
from ontology.store.db import Store
from ontology.store.documents import ConceptRecord, DocumentStore, EvidenceRecord, RelationRecord
from ontology.unstructured.mention_links import MAX_LINKS_PER_CONCEPT, link_mentions


def concept(name, definition="", kind="entity", synonyms=(), chunk="c1", verified=True):
    return ConceptRecord(
        name=name,
        kind=kind,
        definition=definition,
        synonyms=list(synonyms),
        evidence=[EvidenceRecord(chunk, definition, verified)],
    )


def links(concepts, relations=(), chunks=("c1",)):
    found = link_mentions(concepts, list(relations), set(chunks))
    return {(r.subject, r.predicate, r.object) for r in found}


def test_a_definition_naming_another_concept_links_them_with_its_quote():
    rate = concept("투찰률", "투찰 금액을 예정 가격으로 나눈 비율(%).", kind="metric")
    price = concept("예정 가격", "발주처가 입찰 전에 정해 둔 금액.")
    found = link_mentions([rate, price], [], {"c1"})
    assert [(r.subject, r.predicate, r.object) for r in found] == [
        ("투찰률", "related_to", "예정 가격")
    ]
    assert found[0].label == "mentions: 예정 가격"
    assert found[0].evidence == rate.evidence


def test_synonyms_spacing_case_and_particles():
    floor = concept("낙찰 하한율", "하한(%).", synonyms=["하한율"])
    bond = concept("입찰 보증금", "입찰 참가 때 내는 돈.")
    rfp = concept("제안요청서", "요구 사항을 적은 문서.", synonyms=["RFP"])
    a = concept("가격 평가 점수", "하한율보다 낮으면 0점. rfp에 적힌다. 입찰보증금과 무관.")
    assert links([floor, bond, rfp, a]) == {
        ("가격 평가 점수", "related_to", "낙찰 하한율"),
        ("가격 평가 점수", "related_to", "입찰 보증금"),
        ("가격 평가 점수", "related_to", "제안요청서"),
    }


def test_names_match_whole_and_the_longest_wins():
    sub = concept("하도급", "일부를 다른 회사에 맡기는 것.")
    ratio = concept("하도급 비율", "금액 비율.")
    plan = concept("Plan", "A plan.")
    a = concept("상한 규칙", "하도급 비율 상한은 50%. Planning 과 재하도급은 다른 말.")
    assert links([sub, ratio, plan, a]) == {("상한 규칙", "related_to", "하도급 비율")}


def test_short_names_attributes_and_shared_names_link_nothing():
    company = concept("회사", "법인.")
    status = concept("진행 상태", "Column status.", kind="attribute")
    one = concept("계약 A", "첫째.", synonyms=["표준 계약"])
    two = concept("계약 B", "둘째.", synonyms=["표준 계약"])
    a = concept("컨소시엄", "회사 묶음. 진행 상태와 표준 계약을 본다.")
    assert links([company, status, one, two, a]) == set()


def test_formula_names_become_depends_on_and_the_marker_is_not_a_name():
    cost = concept("직접 인건비", "급여 합계.")
    expr = concept("CalculationExpression", "Node type.", synonyms=["Formula"])
    price = concept(
        "손익분기 투찰가", "이익이 0이 되는 금액. Formula: 직접 인건비 × 2.2", kind="metric"
    )
    assert links([cost, expr, price]) == {("손익분기 투찰가", "depends_on", "직접 인건비")}


def test_connected_pairs_and_mutual_mentions_get_one_relation():
    fee = concept("지체상금", "지체상금률로 계산한다.")
    rate = concept("지체상금률", "지체상금 계산에 곱하는 비율.", kind="metric")
    assert links([fee, rate]) == {("지체상금", "related_to", "지체상금률")}
    stated = [RelationRecord("지체상금률", "part_of", "지체상금")]
    assert links([fee, rate], stated) == set()


def test_only_imported_concepts_with_a_verified_quote_are_subjects():
    price = concept("예정 가격", "기준 금액.")
    prose = concept("투찰률", "예정 가격 대비 비율.", chunk="llm")
    unverified = concept("낙찰 하한율", "예정 가격 대비 하한.", verified=False)
    assert links([price, prose, unverified]) == set()


def test_a_listing_links_nothing():
    terms = [concept(f"용어 {i:02d}번", "정의.") for i in range(MAX_LINKS_PER_CONCEPT + 1)]
    listing = concept("용어 목록", ", ".join(t.name for t in terms))
    assert links([*terms, listing]) == set()


GLOSSARY = {
    "rate.md": ("Metric", "투찰률", "투찰 금액을 예정 가격으로 나눈 비율(%)."),
    "price.md": ("Business Term", "예정 가격", "발주처가 입찰 전에 정해 둔 계약 기준 금액."),
    "client.md": ("Business Term", "발주처", "사업을 맡기는 기관."),
}


def test_extract_run_links_glossary_terms(isolated_env, tmp_path):
    settings = Settings.from_env()
    store = Store.for_home(settings.home)
    target = tmp_path / "glossary"
    target.mkdir()
    for name, (kind, title, description) in GLOSSARY.items():
        (target / name).write_text(
            f"---\ntype: {kind}\ntitle: {title}\ndescription: {description}\n---\n# {title}\n",
            encoding="utf-8",
        )

    def boom(*_a, **_k):
        raise AssertionError("no model call expected")

    class Boom:
        invoke = boom

    result = ex.run_extract(
        "glossary",
        target,
        settings=settings,
        store=store,
        backends=ex.Backends(settings, llm=Boom(), judge_llm=Boom(), embedder=boom),
        check_service=False,
        workers=1,
    )
    assert result.status == "succeeded", result
    docs = DocumentStore(store)
    source = store.get_source("glossary")
    relations = {(r.subject, r.predicate, r.object) for r in docs.list_relations(source.id)}
    assert relations == {
        ("투찰률", "related_to", "예정 가격"),
        ("예정 가격", "related_to", "발주처"),
    }
    assert all(e["verified"] for e in docs.evidence_rows(source.id))
    steps = {s.name: s.detail for s in store.get_steps(result.run_id)}
    assert steps["consolidate"]["stats"]["mention_links"] == 2
    assert steps["consolidate"]["config"]["mention_links"]
