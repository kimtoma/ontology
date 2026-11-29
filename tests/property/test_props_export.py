# SPDX-License-Identifier: MIT
"""Properties of the exporters' pure helpers: SPARQL guard, GraphML, OKF, Ossie names."""

from __future__ import annotations

import io
import re
import xml.etree.ElementTree as ET

import pytest
from hypothesis import assume, example, given, settings
from hypothesis import strategies as st

from ontology.export import graphml, okf, ossie
from ontology.playground import sparql

# --- SPARQL: forbidden_keyword / check_query ------------------------------------------------

_SPARQL_CHARS = st.sampled_from(
    list("SELECT WHERE FROM SERVICE LOAD ?s ?p ?o {}<>\"'#.:;*()\n\\uaoA0_")
    + ["SELECT", "WHERE", "FROM", "SERVICE", "LOAD", "PREFIX", "onto:", "ao:", "<x:y>", '"', "#"]
)
sparql_text = st.lists(_SPARQL_CHARS, max_size=25).map("".join)
#: text that cannot end a short string, an IRI or a line comment
_INNER = st.text(
    st.characters(blacklist_characters='"\\<>\n\r', blacklist_categories=("Cs",)), max_size=20
)
_KEYWORD = st.sampled_from(["SERVICE", "FROM", "LOAD", "service", "From", "lOaD"])


@settings(max_examples=60)
@given(sparql_text)
@example("SELECT * FROM <x:g> WHERE { ?s ?p ?o }")
@example("SELECT * WHERE { SERVICE <x:e> { ?s ?p ?o } }")
@example('SELECT ?s WHERE { ?s ?p "\\u0053ERVICE" }')
def test_check_query_raises_only_sparql_errors(query):
    try:
        sparql.check_query(query, {"onto": "http://example.com/onto#"})
    except sparql.SparqlError as exc:
        assert exc.status == 400 and exc.code.startswith("sparql_")


@given(_KEYWORD, _INNER, _INNER)
def test_keywords_inside_strings_iris_comments_are_not_flagged(kw, before, after):
    word = f"{before}{kw}{after}"
    assume("'" not in word)
    for query in (
        f'SELECT ?s WHERE {{ ?s ?p "{word}" }}',
        f"SELECT ?s WHERE {{ ?s ?p '{word}' }}",
        f"SELECT ?s WHERE {{ ?s <http://x/{re.sub(r'[^A-Za-z0-9]', '', word)}> ?o }}",
        f"SELECT ?s WHERE {{ ?s ?p ?o }} # {word}\n",
        f"SELECT ?{kw} WHERE {{ ?{kw} ?p ?o }}",
        f"PREFIX {kw.lower()}x: <http://x/> SELECT ?s WHERE {{ ?s {kw.lower()}x:{kw} ?o }}",
    ):
        assert sparql.forbidden_keyword(query) is None, query


@given(_KEYWORD, st.sampled_from(["", " ", "\n", "\t"]))
def test_keywords_used_as_keywords_are_flagged(kw, space):
    query = {
        "SERVICE": "SELECT * WHERE {{{s}{kw} <x:e> {{ ?s ?p ?o }} }}",
        "FROM": "SELECT *{s} {kw} <x:g> WHERE {{ ?s ?p ?o }}",
        "LOAD": "{s}{kw} <x:g>",
    }[kw.upper()].format(s=space, kw=kw)
    assert sparql.forbidden_keyword(query) == kw.upper()
    with pytest.raises(sparql.SparqlError) as err:
        sparql.check_query(query)
    assert err.value.code == "sparql_forbidden"


_LOCAL = st.from_regex(r"[A-Za-z][A-Za-z0-9_]{0,10}", fullmatch=True)


@settings(max_examples=40)
@given(_LOCAL, st.sampled_from(["onto", "ao"]))
def test_prepare_accepts_ao_as_an_alias_of_onto(local, prefix):
    from rdflib import URIRef

    ns = "http://example.com/onto#"
    prepared = sparql._prepare(f"SELECT ?s WHERE {{ ?s {prefix}:{local} ?o }}", {"onto": ns})
    text = repr(prepared.algebra)
    assert str(URIRef(ns + local)) in text


@given(
    st.sampled_from(["onto", "ao", "x", None]),
    st.one_of(st.none(), st.just("http://base.example/v#")),
    st.one_of(st.none(), st.just("http://o.example/ont"), st.just("http://o.example/ont/")),
)
def test_vocabulary_namespace_prefers_binding_then_base_then_ontology_iri(prefix, base, ont):
    from rdflib import Graph, URIRef
    from rdflib.namespace import OWL, RDF

    g = Graph(bind_namespaces="none")
    bound = "http://bound.example/voc#"
    if prefix:
        g.bind(prefix, bound)
    if ont:
        g.add((URIRef(ont), RDF.type, OWL.Ontology))
    got = sparql.vocabulary_namespace(g, base)
    if prefix in sparql.VOCAB_PREFIXES:
        assert got == bound
    elif base:
        assert got == base
    elif ont:
        assert got == (ont if ont.endswith("/") else ont + "#")
    else:
        assert got is None


# --- GraphML ---------------------------------------------------------------------------------


@given(st.text())
def test_xml_safe_is_an_idempotent_subsequence_that_serializes(value):
    safe = graphml.xml_safe(value)
    assert graphml.xml_safe(safe) == safe
    it = iter(value)
    assert all(ch in it for ch in safe)  # a subsequence of value
    el = ET.Element("d")
    el.text = safe
    el.set("a", safe)
    back = ET.fromstring(ET.tostring(el, encoding="unicode"))
    # XML parsers normalize CR/CRLF in text to LF (XML 1.0 2.11): the only change
    assert back.text in (safe.replace("\r\n", "\n").replace("\r", "\n"), None) or safe == ""
    assert back.get("a") == safe


_NODE = st.text(max_size=6)
_ATTRS = st.dictionaries(st.sampled_from(["type", "label", "x y", "quotes"]), st.text(max_size=8))


@given(
    st.lists(st.tuples(_NODE, _ATTRS), max_size=6),
    st.lists(st.tuples(_NODE, _NODE, _ATTRS), max_size=12),
    st.text(max_size=5),
)
def test_graphml_edge_ids_are_unique_and_the_document_round_trips(nodes, edges, name):
    before = dict(ET._namespace_map)
    g = graphml.Graph(name)
    for node, attrs in nodes:
        g.add_node(node, **attrs)
    for u, v, attrs in edges:
        g.add_edge(u, v, **attrs)
    # parallel edges are numbered from 0 per (u, v)
    seen: dict[tuple[str, str], int] = {}
    for u, v, key, _ in g.edges:
        assert key == seen.get((u, v), 0)
        seen[(u, v)] = key + 1
    buf = io.BytesIO()
    graphml.to_xml(g).write(buf, encoding="utf-8", xml_declaration=True)
    assert dict(ET._namespace_map) == before  # no process-wide prefix registered
    root = ET.fromstring(buf.getvalue())
    ns = {"g": graphml.GRAPHML_NS}
    ids = [e.get("id") for e in root.iter(f"{{{graphml.GRAPHML_NS}}}edge")]
    assert len(ids) == len(set(ids)) == len(g.edges)
    keys = [k.get("id") for k in root.findall("g:key", ns)]
    assert len(keys) == len(set(keys))


# --- OKF frontmatter -------------------------------------------------------------------------

_YAML_SCALAR = st.one_of(
    st.text(st.characters(blacklist_categories=("Cs", "Cc")), max_size=15),
    st.integers(-(10**6), 10**6),
    st.booleans(),
    st.none(),
)
_YAML = st.recursive(
    _YAML_SCALAR,
    lambda inner: st.one_of(
        st.lists(inner, max_size=3),
        st.dictionaries(
            st.text(st.characters(blacklist_categories=("Cs", "Cc")), max_size=6), inner, max_size=3
        ),
    ),
    max_leaves=8,
)


@given(
    st.dictionaries(st.from_regex(r"[a-z_]{1,8}", fullmatch=True), _YAML, max_size=5),
    st.text(max_size=40),
)
def test_frontmatter_round_trips(meta, body):
    meta2, body2, error = okf.split_frontmatter(okf.frontmatter(meta) + body)
    assert error is None and meta2 == meta and body2 == body


@given(st.text(max_size=60))
def test_split_frontmatter_never_raises(text):
    meta, body, error = okf.split_frontmatter(text)
    assert meta is None or isinstance(meta, dict) or error is not None


# --- Ossie names and pointers ----------------------------------------------------------------


@given(st.text(max_size=30))
def test_verbal_has_no_braces_and_keeps_length(text):
    out = ossie._verbal(text)
    assert "{" not in out and "}" not in out and len(out) == len(text)
    assert ossie._verbal(out) == out


@given(st.text(max_size=30), st.sampled_from(["Concept", "Thing"]))
@example("1st", "Concept")
@example("ǅ", "Concept")
def test_concept_name_is_an_identifier_or_the_fallback(label, fallback):
    name = ossie.concept_name(label, fallback)
    assert name == fallback or (name.isidentifier() and name[0].isalpha())


@given(st.text(max_size=30))
def test_relationship_name_is_an_identifier_or_the_fallback(text):
    name = ossie.relationship_name(text)
    assert name == "rel" or (name.isidentifier() and name[0].isalpha() and "__" not in name)


def _unpointer(ptr: str) -> list[str]:
    if ptr == "/":
        return []
    return [p.replace("~1", "/").replace("~0", "~") for p in ptr[1:].split("/")]


@given(st.lists(st.one_of(st.text(max_size=6), st.integers(0, 99)), max_size=5))
@example(["~1", "/"])
@example(["a/b", "~"])
def test_pointer_is_reversible(path):
    ptr = ossie.pointer(path)
    assert ptr.startswith("/")
    if path and path != [""]:
        assert _unpointer(ptr) == [str(p) for p in path]


@given(st.lists(st.one_of(st.integers(), st.text(max_size=2)), min_size=1, max_size=15))
def test_schema_errors_list_array_indexes_in_numeric_order(items):
    from jsonschema import Draft202012Validator

    validator = Draft202012Validator({"type": "array", "items": {"type": "boolean"}})
    original = ossie._validator
    ossie._validator = lambda kind: validator  # type: ignore[assignment]
    try:
        errors = ossie.schema_errors("semantic_model", items)
    finally:
        ossie._validator = original  # type: ignore[assignment]
    indexes = [int(e.split(":", 1)[0].lstrip("/")) for e in errors]
    assert indexes == sorted(indexes) == list(range(len(items)))
