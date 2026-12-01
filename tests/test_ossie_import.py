# SPDX-License-Identifier: MIT
"""Importing an Ossie document as a documents source: no model call, verified evidence."""

from pathlib import Path

import pytest
import yaml

from ontology import formats
from ontology.config import Settings
from ontology.engine import extract as ex
from ontology.store.db import Store
from ontology.store.documents import DocumentStore
from ontology.unstructured import chunker, ossie_import, readers

FIXTURE = Path(__file__).parent / "fixtures" / "ossie" / "mobile.yaml"


class Boom:
    def structured(self, *a):
        raise AssertionError("an imported ontology must not call a model")

    text = structured


def _boom_embed(texts):
    raise AssertionError("an import-only source must not embed for the merge judge")


def _extract_all(doc, **sizes):
    chunks = chunker.chunk(doc, **sizes)
    return chunks, [ossie_import.extract_chunk(c.text) for c in chunks]


def test_semantic_model_becomes_fact_line_sections():
    doc = readers.read_document(FIXTURE)
    assert doc.engine == ossie_import.ENGINE
    assert doc.title == "mobile_monthly_contract"
    paths = [s.path for s in doc.sections]
    assert "mobile_monthly_contract > mbl_behavior_month" in paths
    assert "mobile_monthly_contract > mbl_behavior_month > 기준년월" in paths
    assert "mobile_monthly_contract > metrics > OTT모바일데이터사용량합" in paths
    assert "mobile_monthly_contract > relationships > behavior_to_contract" in paths
    # 2 datasets + 7 fields + 1 metric + 1 relationship
    assert len(doc.sections) == 11


@pytest.mark.parametrize("sizes", [{}, {"max_tokens": 60, "pack_tokens": 60}])
def test_chunks_extract_to_the_models_concepts_and_relations(sizes):
    doc = readers.read_document(FIXTURE)
    chunks, extractions = _extract_all(doc, **sizes)
    concepts = {}
    for ext in extractions:
        for c in ext.concepts:
            assert c.evidence_verified, c
            if c.definition:
                concepts[c.name] = c
    assert {n: c.kind for n, c in concepts.items()} == {
        "mbl_behavior_month": "entity",
        "svc_cont_month": "entity",
        "서비스계약아이디": "attribute",
        "기준년월": "attribute",
        "송신통화업종카테고리명1": "attribute",
        "넷플릭스모바일데이터사용량": "attribute",
        "유튜브모바일데이터사용량": "attribute",
        "OTT모바일데이터사용량합": "metric",
    }
    relations = {(r.subject, r.predicate, r.object) for e in extractions for r in e.relations}
    assert ("mbl_behavior_month", "has_attribute", "기준년월") in relations
    assert ("svc_cont_month", "has_attribute", "기준년월") in relations
    assert ("mbl_behavior_month", "measured_by", "OTT모바일데이터사용량합") in relations
    assert ("mbl_behavior_month", "related_to", "svc_cont_month") in relations
    assert len(relations) == 9
    assert all(r.evidence_verified for e in extractions for r in e.relations)
    # every relation's ends are concepts of the same chunk (consolidation resolves by chunk)
    for ext in extractions:
        names = {c.name for c in ext.concepts}
        assert all(r.subject in names and r.object in names for r in ext.relations)


def test_field_details_survive():
    doc = readers.read_document(FIXTURE)
    _, extractions = _extract_all(doc)
    by_name = {}
    for c in (c for e in extractions for c in e.concepts):
        # as consolidation does: of the concepts sharing a name, the fullest definition
        if len(c.definition) > len(by_name[c.name].definition if c.name in by_name else ""):
            by_name[c.name] = c
    field = by_name["송신통화업종카테고리명1"]
    assert "SND_CTGRY_NM1" in field.synonyms and "송신건수1위업종" in field.synonyms
    assert "1위 업종 카테고리 이름" in field.definition
    assert "음식점-한식" in field.definition
    assert "익월 11일" in by_name["기준년월"].definition
    dataset = by_name["mbl_behavior_month"]
    assert "월별 이용 행태" in dataset.synonyms
    assert "기준년월" in dataset.attributes
    metric = by_name["OTT모바일데이터사용량합"]
    assert "ott_data_usage_sum" in metric.synonyms
    assert "SUM(COALESCE(" in metric.definition


def test_wrapped_semantic_model_and_json(tmp_path):
    model = yaml.safe_load(FIXTURE.read_text(encoding="utf-8"))
    version = model.pop("version")
    wrapped = tmp_path / "wrapped.yml"
    wrapped.write_text(
        yaml.safe_dump({"version": version, "semantic_model": [model]}, allow_unicode=True),
        encoding="utf-8",
    )
    assert len(readers.read_document(wrapped).sections) == 11
    import json

    as_json = tmp_path / "model.json"
    as_json.write_text(json.dumps({"version": version, **model}), encoding="utf-8")
    assert len(readers.read_document(as_json).sections) == 11


def test_ossie_ontology_document(tmp_path):
    path = tmp_path / "ontology.yaml"
    path.write_text(
        yaml.safe_dump(
            {
                "version": "0.2.0",
                "name": "sales",
                "ontology": [
                    {"concept": "Party", "type": "EntityType", "description": "A party"},
                    {
                        "concept": "Customer",
                        "type": "EntityType",
                        "description": "Someone who buys",
                        "extends": ["Party"],
                        "relationships": [
                            {
                                "name": "customer_name",
                                "verbalizes": ["{Customer} has {Name}"],
                                "roles": [{"concept": "Name"}],
                            },
                            {
                                "name": "places",
                                "verbalizes": ["{Customer} places {Order}"],
                                "roles": [{"concept": "Order"}],
                            },
                        ],
                    },
                    {"concept": "Order", "type": "EntityType"},
                    {"concept": "Name", "type": "ValueType"},
                ],
            }
        ),
        encoding="utf-8",
    )
    _, extractions = _extract_all(readers.read_document(path))
    relations = {(r.subject, r.predicate, r.object) for e in extractions for r in e.relations}
    assert relations == {
        ("Customer", "is_a", "Party"),
        ("Customer", "has_attribute", "Name"),
        ("Customer", "related_to", "Order"),
    }


def test_other_yaml_and_json_are_refused_alone_and_ignored_in_a_folder(tmp_path):
    (tmp_path / "config.yaml").write_text("debug: true\n", encoding="utf-8")
    (tmp_path / "data.json").write_text("[1, 2]", encoding="utf-8")
    (tmp_path / "broken.yml").write_text("a: [", encoding="utf-8")
    (tmp_path / "model.yaml").write_text(FIXTURE.read_text(encoding="utf-8"), encoding="utf-8")
    (tmp_path / "note.md").write_text("# Note\n\ntext", encoding="utf-8")
    found = [p.name for p in readers.discover_documents(tmp_path)]
    assert found == ["model.yaml", "note.md"]
    with pytest.raises(readers.ReadError) as err:
        readers.read_document(tmp_path / "config.yaml")
    assert err.value.code == "NOT_OSSIE"


def test_formats_list_the_import_suffixes():
    described = formats.describe()["documents"]
    for ext in (".yaml", ".yml", ".json"):
        assert described[ext]["engine"] == "native"
        assert "Ossie" in described[ext]["note"]


def test_extract_run_imports_without_a_model(isolated_env, tmp_path):
    settings = Settings.from_env()
    store = Store.for_home(settings.home)
    target = tmp_path / "onto"
    target.mkdir()
    (target / "mobile.yaml").write_text(FIXTURE.read_text(encoding="utf-8"), encoding="utf-8")
    backends = ex.Backends(settings, llm=Boom(), judge_llm=Boom(), embedder=_boom_embed)

    def run():
        return ex.run_extract(
            "imported",
            target,
            settings=settings,
            store=store,
            backends=backends,
            check_service=False,
            workers=2,
        )

    result = run()
    assert result.status == "succeeded", result
    docs = DocumentStore(store)
    source = store.get_source("imported")
    concepts = {c.name: c for c in docs.list_concepts(source.id)}
    assert len(concepts) == 8
    assert concepts["기준년월"].kind == "attribute"
    relations = {(r.subject, r.predicate, r.object) for r in docs.list_relations(source.id)}
    assert len(relations) == 9
    evidence = docs.evidence_rows(source.id)
    assert evidence and all(e["verified"] for e in evidence)
    steps = {s.name: s.detail for s in store.get_steps(result.run_id)}
    assert steps["extract"]["paths"] == {"import": steps["extract"]["imported"]}
    assert steps["consolidate"]["config"]["semantic_merge"] is False
    # nothing changed: the second run reads, extracts and consolidates nothing again
    again = run()
    assert again.status == "succeeded"
    steps = {s.name: s.detail for s in store.get_steps(again.run_id)}
    assert steps["extract"]["imported"] == 0
    assert steps["consolidate"]["action"] == "unchanged"


OKF_CONCEPT = """---
type: Metric
title: 낙찰 하한율
description: 예정 가격 대비 이 비율보다 낮게 쓰면 적격심사에서 탈락하는 하한(%).
status: stable
---
# 낙찰 하한율

## 업무 정의

예정 가격 대비 이 비율보다 낮게 쓰면 적격심사에서 탈락하는 하한(%).

## 동의어

```json
[ "하한율", "낙찰하한율" ]
```

## 비즈니스 의미

투찰률이 이 값보다 낮으면 덤핑으로 보아 탈락.

## 업무 산식

```text
예정가격 × 0.87745
```
"""


def test_okf_glossary_concept_is_imported_and_the_index_is_skipped(tmp_path):
    bundle = tmp_path / "okf"
    (bundle / "concepts").mkdir(parents=True)
    (bundle / "index.md").write_text('---\nokf_version: "0.2"\n---\n# Glossary\n\n* [a](/a.md)\n')
    (bundle / "manifest.json").write_text('{"okf_version": "0.2"}')
    (bundle / "concepts" / "a.md").write_text(OKF_CONCEPT, encoding="utf-8")
    (bundle / "concepts" / "prose.md").write_text("---\ntitle: Notes\n---\n# Notes\n\ntext\n")
    found = [p.name for p in readers.discover_documents(bundle, recursive=True)]
    assert found == ["a.md", "prose.md"]
    doc = readers.read_document(bundle / "concepts" / "a.md")
    assert doc.engine == ossie_import.ENGINE and doc.title == "낙찰 하한율"
    (concept,) = ossie_import.extract_chunk(chunker.chunk(doc)[0].text).concepts
    assert (concept.name, concept.kind) == ("낙찰 하한율", "metric")
    assert concept.synonyms == ["하한율", "낙찰하한율"]
    assert "덤핑으로 보아 탈락" in concept.definition
    assert "Formula: 예정가격 × 0.87745" in concept.definition
    assert concept.evidence_verified
    # Markdown without an OKF concept type stays prose for the extraction model
    assert readers.read_document(bundle / "concepts" / "prose.md").engine == "native"


def test_context_graph_tables_columns_joins_grains_and_node_types(tmp_path):
    import json

    graph = {
        "schema_version": "structured-context-source/1",
        "graph": {
            "models": {"수주전략": {}},
            "nodes": [
                {
                    "id": "tbl:bid_project",
                    "kind": "Table",
                    "label": "bid_project",
                    "grain": "프로젝트",
                    "source": "s.bid_project",
                    "primary_key": ["project_id"],
                    "description": "제안 대상 사업",
                },
                {
                    "id": "tbl:os_log",
                    "kind": "Table",
                    "label": "os_log",
                    "grain": "로그",
                    "source": "s.os_log",
                },
                {"id": "tbl:okf:node_types", "kind": "Table", "label": "okf_node_types"},
                {
                    "id": "col:프로젝트.project_id",
                    "kind": "Column",
                    "name": "project_id",
                    "label": "프로젝트 아이디",
                    "datatype": "String",
                    "description": "사업을 가리키는 값",
                },
                {"id": "topic:x", "kind": "Topic", "label": "태그"},
                {
                    "id": "val:n/Rule.md",
                    "kind": "Value",
                    "label": "참여 제한",
                    "path": "node_types/Rule.md",
                },
                {
                    "id": "val:n/Project.md",
                    "kind": "Value",
                    "label": "사업",
                    "path": "node_types/Project.md",
                },
                {
                    "id": "val:e/applies.md",
                    "kind": "Value",
                    "label": "governs",
                    "path": "edge_types/appliesTo.md",
                    "attrs": {"sourceNodeType": "Rule", "targetNodeType": "Project"},
                },
            ],
            "edges": [
                {"src": "col:프로젝트.project_id", "type": "in", "dst": "tbl:bid_project"},
                {"src": "col:프로젝트.project_id", "type": "in", "dst": "tbl:os_log"},
                {
                    "src": "tbl:os_log",
                    "type": "joins",
                    "dst": "tbl:bid_project",
                    "keys": ["project_id"],
                },
                {"src": "tbl:os_log", "type": "join_path", "dst": "tbl:bid_project"},
            ],
            "grains": [
                {"name": "프로젝트", "identifiers": ["project_id"], "tables": ["bid_project"]},
                {
                    "name": "로그",
                    "identifiers": ["log_id"],
                    "tables": ["os_log"],
                    "parents": ["프로젝트"],
                },
            ],
        },
    }
    path = tmp_path / "semantic-graph.json"
    path.write_text(json.dumps(graph, ensure_ascii=False), encoding="utf-8")
    doc = readers.read_document(path)
    assert doc.title == "수주전략"
    _, extractions = _extract_all(doc)
    kinds = {c.name: c.kind for e in extractions for c in e.concepts}
    assert kinds == {
        "bid_project": "entity",
        "os_log": "entity",
        "프로젝트": "entity",
        "로그": "entity",
        "프로젝트 아이디": "attribute",
        "Rule": "entity",
        "Project": "entity",
    }
    relations = {
        (r.subject, r.predicate, r.object, r.label) for e in extractions for r in e.relations
    }
    assert relations == {
        ("bid_project", "has_attribute", "프로젝트 아이디", ""),
        ("os_log", "has_attribute", "프로젝트 아이디", ""),
        ("bid_project", "part_of", "프로젝트", ""),
        ("os_log", "part_of", "로그", ""),
        ("로그", "belongs_to", "프로젝트", ""),
        ("os_log", "related_to", "bid_project", "joins on project_id"),
        ("Rule", "related_to", "Project", "appliesTo: governs"),
    }
    assert all(c.evidence_verified for e in extractions for c in e.concepts)
