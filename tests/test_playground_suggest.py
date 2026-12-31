# SPDX-License-Identifier: MIT
"""Playground suggestions written from the project's own ontology, and the input router."""

import re

import pytest

from ontology.export import rdf
from ontology.ontology.model import MergedOntology, OClass, OProperty
from ontology.playground import suggest


def _model(structured: bool = False) -> MergedOntology:
    model = MergedOntology(name="kotra", base="https://example.org/onto/")
    add = model.classes.__setitem__
    add("c-bid", OClass("c-bid", "bid_project", "document", kind="entity"))
    add("c-grain", OClass("c-grain", "프로젝트", "document", kind="entity"))
    add("c-rule", OClass("c-rule", "rule_pack", "document", kind="entity"))
    add("c-id", OClass("c-id", "프로젝트 아이디", "document", kind="attribute"))
    add(
        "c-rate",
        OClass(
            "c-rate",
            "낙찰 하한율",
            "document",
            kind="metric",
            extra_types=["Metric"],
            definitions=["예정 가격 대비 하한"],
            alt_labels=["하한율"],
        ),
    )
    if structured:
        add(
            "term-1",
            OClass("term-1", "계약", "structured", tables=["public.contracts"], term_id="1"),
        )

    def prop(local, kind, s, o, label):
        model.properties[local] = OProperty(
            local, kind, label, s, o if kind == "object" else "LITERAL", "document",
            subject_node=s, object_node=o,
        )  # fmt: skip

    prop("r1", "datatype", "c-bid", "c-id", "bid_project has_attribute 프로젝트 아이디")
    prop("r2", "object", "c-bid", "c-grain", "bid_project part_of 프로젝트")
    prop("r3", "object", "c-rule", "c-bid", "rule_pack related_to bid_project")
    return model


def test_chat_examples_name_the_projects_own_concepts():
    out = suggest.suggestions(_model(), [], "ko")
    chat = out["chat"]["examples"]
    assert chat[0] == "낙찰 하한율의 정의를 알려 주세요."
    assert "bid_project에는 어떤 속성이 있나요?" in chat
    assert any("사이의 관계" in q and "bid_project" in q for q in chat)
    assert "낙찰 하한율" in out["chat"]["placeholder"]
    # an attribute is never offered as the subject of a question
    assert not any(q.startswith("프로젝트 아이디") for q in chat)
    assert out["graph"] == {"center": "c-bid"}  # the most connected class
    english = suggest.suggestions(_model(), [], "en")["chat"]["examples"]
    assert english[0] == "How is 낙찰 하한율 defined?"
    assert suggest.suggestions(_model(), [], "fr")["lang"] == "en"


def test_data_questions_need_a_structured_source():
    without = suggest.suggestions(_model(), [], "ko")["sql"]
    assert without == {
        "available": False,
        "sources": [],
        "examples": [],
        "placeholder": "이 프로젝트에는 빌드된 표 소스가 없어 데이터 질문을 쓸 수 없습니다.",
    }
    with_source = suggest.suggestions(_model(structured=True), ["erp"], "ko")["sql"]
    assert with_source["available"] and with_source["sources"] == ["erp"]
    assert with_source["examples"][0] == "계약 데이터는 모두 몇 건인가요?"
    assert "계약" in with_source["placeholder"]


def test_an_empty_ontology_still_answers():
    out = suggest.suggestions(MergedOntology(name="x", base="https://example.org/"), [], "ko")
    assert out["chat"] == {"examples": [], "placeholder": "이 온톨로지에 물어보세요"}
    assert out["graph"] == {"center": None}
    assert all(not e["id"].startswith("project-") for e in out["sparql"]["examples"])


def test_project_sparql_examples_run_and_find_the_named_class():
    model = _model()
    graph = rdf.to_graph(model)
    examples = {e["id"]: e for e in suggest.sparql_examples(model, "ko")}
    assert list(examples)[:4] == [
        "project-properties",
        "project-linked",
        "project-search",
        "project-metrics",
    ]
    assert examples["project-properties"]["title"] == "bid_project의 속성"
    prefixes = "\n".join(f"PREFIX {p}: <{ns}>" for p, ns in graph.namespaces())
    rows = {k: list(graph.query(prefixes + "\n" + e["query"])) for k, e in examples.items()}
    assert len(rows["project-properties"]) == 2  # r1 and r2 have bid_project as domain
    assert {str(r[1]) for r in rows["project-linked"]} == {"프로젝트", "rule_pack"}
    assert [str(r[1]) for r in rows["project-search"]] == ["bid_project"]
    assert [(str(r[1]), str(r[2])) for r in rows["project-metrics"]] == [
        ("낙찰 하한율", "예정 가격 대비 하한")
    ]
    # no structured Term: the Term and alignment examples are left out
    assert "term-synonyms" not in examples and "aligned-concepts" not in examples
    assert "classes" in examples
    with_terms = {e["id"] for e in suggest.sparql_examples(_model(structured=True))}
    assert {"term-synonyms", "aligned-concepts"} <= with_terms


def test_a_label_that_cannot_be_quoted_is_not_put_in_a_query():
    model = _model()
    model.classes["c-bid"].label = 'bid "project"'
    ids = [e["id"] for e in suggest.sparql_examples(model)]
    # the next connected class takes its place; nothing unescaped reaches a query
    assert all('bid "project"' not in e["query"] for e in suggest.sparql_examples(model))
    assert "project-properties" in ids


@pytest.mark.parametrize(
    ("text", "structured", "mode", "reason"),
    [
        ("SELECT ?c WHERE { ?c a owl:Class } LIMIT 5", True, "sparql", "sparql_query"),
        ("PREFIX ex: <http://x/>\nASK { ?s ?p ?o }", False, "sparql", "sparql_query"),
        ("# classes\nselect ?c where { ?c a owl:Class }", False, "sparql", "sparql_query"),
        ("select * from contracts limit 5", True, "sql", "sql_text"),
        ("select * from contracts limit 5", False, "chat", "no_structured_source"),
        ("계약은 모두 몇 건인가요?", True, "sql", "data_question"),
        ("계약금액 상위 5건을 보여줘", True, "sql", "data_question"),
        ("How many customers are there?", True, "sql", "data_question"),
        ("계약은 모두 몇 건인가요?", False, "chat", "no_structured_source"),
        ("낙찰 하한율의 정의를 알려 주세요.", True, "chat", "ontology_question"),
        ("SPARQL이 뭔가요?", True, "chat", "ontology_question"),
        ("Describe how a bid is approved", True, "chat", "ontology_question"),
        ("select the best strategy for this bid", True, "chat", "ontology_question"),
    ],
)
def test_route(text, structured, mode, reason):
    assert suggest.route(text, has_structured=structured) == {"mode": mode, "reason": reason}


def test_examples_name_a_term_without_its_internal_database():
    """The engine keeps Term names unique across projects by appending the table; the
    questions and titles show the plain name, the query keeps the stored label."""
    raw = "Contract (ontology_src_guide__quick.public.contracts)"
    model = _model()
    model.classes["term-1"] = OClass(
        "term-1", raw, "structured", tables=["public.contracts"], term_id="1"
    )
    model.classes["term-2"] = OClass(
        "term-2",
        "Customer (ontology_src_quick2.public.customers)",
        "structured",
        tables=["public.customers"],
        term_id="2",
    )
    for i, other in enumerate(("c-bid", "c-grain", "c-rule", "term-2", "c-id")):
        model.properties[f"t{i}"] = OProperty(
            f"t{i}", "object", "x", "term-1", other, "structured",
            subject_node="term-1", object_node=other,
        )  # fmt: skip
    out = suggest.suggestions(model, ["quick"], "en")
    shown = [
        *out["chat"]["examples"],
        out["chat"]["placeholder"],
        *out["sql"]["examples"],
        out["sql"]["placeholder"],
        *(e["title"] + e["description"] for e in out["sparql"]["examples"]),
    ]
    assert "What attributes does Contract have?" in shown
    assert "How many rows of Contract are there?" in shown
    assert "How many rows of Customer are there?" in shown
    assert not any("ontology_src_" in text for text in shown)
    by_id = {e["id"]: e for e in out["sparql"]["examples"]}
    assert by_id["project-properties"]["title"] == "Properties of Contract"
    assert f'FILTER(STR(?name) = "{raw}")' in by_id["project-properties"]["query"]
    assert (
        suggest.display_name("Annual Recurring Revenue (ARR)") == "Annual Recurring Revenue (ARR)"
    )
    assert suggest.display_name("Contract (sales.public.contracts)") == "Contract"


def test_builtin_sparql_examples_are_titled_in_the_asked_language():
    from ontology.playground.sparql import EXAMPLES

    ko = {e["id"]: e for e in suggest.builtin_examples("ko")}
    en = {e["id"]: e for e in suggest.builtin_examples("en")}
    assert list(ko) == list(en) == [e["id"] for e in EXAMPLES]
    hangul = re.compile("[가-힣]")
    for example in EXAMPLES:
        key = example["id"]
        assert hangul.search(ko[key]["title"]) and hangul.search(ko[key]["description"]), key
        assert en[key]["title"] == example["title"]
        assert ko[key]["query"] == en[key]["query"] == example["query"]  # never translated
    assert suggest.builtin_examples("fr") == suggest.builtin_examples("en")
    assert EXAMPLES[0]["title"] == "Classes"  # the shared list is not edited in place
    titles = {e["id"]: e["title"] for e in suggest.sparql_examples(_model(structured=True), "ko")}
    assert titles["classes"] == ko["classes"]["title"]
