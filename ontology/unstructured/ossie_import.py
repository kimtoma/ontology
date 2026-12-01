# SPDX-License-Identifier: MIT
"""Importing an existing ontology: an Apache Ossie document inside a documents source.

A ``.yaml``/``.yml``/``.json`` file of a documents source is read as an Ossie document:

* a **semantic model** (``datasets`` / ``relationships`` / ``metrics``; also the wrapped
  ``semantic_model: [...]`` shape and the KT extension keys ``logical_name``,
  ``business_purpose``, ``top_values``), or
* an **ontology** (``ontology: [{concept, type, extends, relationships}]``), which is what
  Ontology's own export writes (``ossie/ontology.yaml``).

Nothing is sent to a model. :func:`read_ossie` renders the document as *fact lines*, one
small section per dataset, field, metric and relationship, and the extract step turns each
chunk's lines back into concepts and relations with :func:`extract_chunk`. The lines are
the chunk text, so every imported concept and relation keeps a verbatim, verified quote as
its evidence, and everything after extraction (consolidation by name, alignment against
structured Terms, review, graph, playground, exports) treats the import like any other
documents source.

Mapping of a semantic model:

=================  ==========  ====================================================
Ossie              concept     notes
=================  ==========  ====================================================
dataset            entity      synonyms: its name, the source table, ``ai_context``
field              attribute   named by ``logical_name``/``label``; the column name is
                               a synonym; ``<dataset> has_attribute <field>``
metric             metric      ``<dataset> measured_by <metric>`` for every dataset
                               its expression names
relationship       (relation)  ``<from> related_to <to>``, labelled with the join
=================  ==========  ====================================================

Fields that share a name across datasets (a join key such as ``BASE_YM``) become one
attribute concept linked to each dataset: consolidation merges concepts by name.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import yaml

from ontology.unstructured.schemas import (
    MAX_EVIDENCE_CHARS,
    ValidatedConcept,
    ValidatedExtraction,
    ValidatedRelation,
    clean_name,
    collapse_ws,
    evidence_verified,
)

#: ``documents.engine`` of an imported document (the extract step keys on it).
ENGINE = "import"
SUFFIXES: frozenset[str] = frozenset({".yaml", ".yml", ".json"})
#: Bump when the fact lines or the mapping change, so stored imports are read again.
FORMAT_VERSION = "3"
#: OKF concept ``type`` values read as glossary entries (anything else stays prose).
OKF_CONCEPT_TYPES = {"business term": "entity", "business concept": "entity", "metric": "metric"}
OKF_SYNONYM_HEADINGS = frozenset({"동의어", "유사어", "synonyms", "aliases"})
OKF_MEANING_HEADINGS = frozenset({"비즈니스 의미", "business meaning"})
OKF_FORMULA_HEADINGS = frozenset({"업무 산식", "formula", "calculation"})
CONTEXT_GRAPH_SCHEMA = "structured-context-source/"
SEP = " :: "
LIST_SEP = " ; "
PATH_SEP = " > "
MAX_DEFINITION_CHARS = 1500
MAX_LIST_ITEMS = 40
KINDS = frozenset({"entity", "metric", "rule", "process", "attribute", "other"})
PREDICATES = frozenset(
    {
        "is_a",
        "part_of",
        "has_attribute",
        "measured_by",
        "governed_by",
        "produces",
        "consumes",
        "owns",
        "belongs_to",
        "depends_on",
        "related_to",
    }
)


class OssieFormatError(ValueError):
    """The file is not an Ossie document this importer reads."""


# --- parsing ----------------------------------------------------------------------------


def parse(text: str, *, suffix: str = ".yaml") -> dict[str, Any]:
    """The document of *text* (YAML, or JSON for ``.json``); raises
    :class:`OssieFormatError` when it is not a semantic model or an ontology."""
    try:
        doc = json.loads(text) if suffix == ".json" else yaml.safe_load(text)
    except (ValueError, yaml.YAMLError) as exc:
        raise OssieFormatError(
            f"not valid {'JSON' if suffix == '.json' else 'YAML'}: {exc}"
        ) from exc
    if not isinstance(doc, dict) or kind_of(doc) is None:
        raise OssieFormatError(
            "not an ontology this importer reads: expected an Ossie semantic model "
            "(`datasets` or `semantic_model`), an Ossie ontology (`ontology`) or a "
            f"context graph (`schema_version: {CONTEXT_GRAPH_SCHEMA}N`)"
        )
    return doc


def kind_of(doc: dict[str, Any]) -> str | None:
    """``semantic_model`` | ``ontology`` | ``context_graph`` | ``None``."""
    graph = doc.get("graph")
    if (
        str(doc.get("schema_version") or "").startswith(CONTEXT_GRAPH_SCHEMA)
        and isinstance(graph, dict)
        and isinstance(graph.get("nodes"), list)
    ):
        return "context_graph"
    if isinstance(doc.get("datasets"), list) or isinstance(doc.get("semantic_model"), list):
        return "semantic_model"
    if isinstance(doc.get("ontology"), list):
        return "ontology"
    return None


def _models(doc: dict[str, Any]) -> list[dict[str, Any]]:
    if isinstance(doc.get("semantic_model"), list):
        return [m for m in doc["semantic_model"] if isinstance(m, dict)]
    return [doc]


# --- fact lines -------------------------------------------------------------------------


def _value(text: Any) -> str:
    """One-line value that cannot be mistaken for a separator."""
    out = collapse_ws(text)
    while "::" in out:
        out = out.replace("::", ":")
    return out


def _name(text: Any) -> str:
    return clean_name(_value(text))


def _items(values: Iterable[Any], exclude: Iterable[str] = ()) -> list[str]:
    seen = {clean_name(x).casefold() for x in exclude}
    out: list[str] = []
    for value in values:
        item = _name(str(value).replace(";", ","))
        if item and item.casefold() not in seen:
            seen.add(item.casefold())
            out.append(item)
    return out[:MAX_LIST_ITEMS]


def concept_lines(
    kind: str,
    name: str,
    definition: str,
    synonyms: Iterable[Any] = (),
    attributes: Iterable[Any] = (),
) -> list[str]:
    name = _name(name)
    lines = [SEP.join(["concept", kind, name, _value(definition)[:MAX_DEFINITION_CHARS]])]
    if syn := _items(synonyms, [name]):
        lines.append(SEP.join(["synonyms", name, LIST_SEP.join(syn)]))
    if attrs := _items(attributes):
        lines.append(SEP.join(["attributes", name, LIST_SEP.join(attrs)]))
    return lines


def relation_line(
    subject: tuple[str, str], predicate: str, obj: tuple[str, str], label: str = ""
) -> str:
    """``subject`` and ``obj`` are ``(kind, name)``: a chunk that holds only this line still
    knows both ends."""
    parts = ["relation", subject[0], _name(subject[1]), predicate, obj[0], _name(obj[1])]
    if shown := _value(label):
        parts.append(shown)  # no trailing separator: editors and chunking strip line ends
    return SEP.join(parts)


def _sql(expression: Any) -> str:
    if isinstance(expression, str):
        return _value(expression)
    if not isinstance(expression, dict):
        return ""
    if expression.get("sql"):
        return _value(expression["sql"])
    for dialect in expression.get("dialects") or []:
        if isinstance(dialect, dict) and dialect.get("expression"):
            return _value(dialect["expression"])
    return ""


def _synonyms(item: dict[str, Any]) -> list[str]:
    context = item.get("ai_context")
    found = context.get("synonyms") if isinstance(context, dict) else None
    return [str(s) for s in found] if isinstance(found, list) else []


def _display(item: dict[str, Any]) -> str:
    return _name(item.get("logical_name") or item.get("label") or item.get("name") or "")


def _sentence(text: Any) -> str:
    out = _value(text)
    return out if not out or out[-1] in ".!?。" else out + "."


def _field_definition(field: dict[str, Any], dataset: str) -> str:
    parts = [_sentence(field.get("description")), _sentence(field.get("business_purpose"))]
    where = f"Column {_value(field.get('name'))} of dataset {dataset}"
    if field.get("datatype"):
        where += f", datatype {_value(field['datatype'])}"
    parts.append(where + ".")
    top = field.get("top_values")
    if isinstance(top, list) and top:
        parts.append("Typical values: " + ", ".join(_value(v) for v in top[:10]) + ".")
    return " ".join(p for p in parts if p)


def _metric_units(
    metric: dict[str, Any], datasets: dict[str, str], owner: str | None
) -> tuple[str, list[str]] | None:
    name = _display(metric)
    if not name:
        return None
    sql = _sql(metric.get("expression"))
    definition = " ".join(
        p for p in (_sentence(metric.get("description")), f"Expression: {sql}" if sql else "") if p
    )
    lines = concept_lines(
        "metric",
        name,
        definition or f"Metric {name}.",
        [metric.get("name") or "", *_synonyms(metric)],
    )
    measured = [owner] if owner else []
    measured += [
        shown
        for raw, shown in datasets.items()
        if shown not in measured and re.search(rf"(?<![\w.]){re.escape(raw)}\.", sql)
    ]
    for dataset in measured:
        lines.append(relation_line(("entity", dataset), "measured_by", ("metric", name)))
    return name, lines


def _semantic_model_units(model: dict[str, Any]) -> list[tuple[str, list[str]]]:
    """``(section path, fact lines)`` per dataset, field, metric and relationship."""
    units: list[tuple[str, list[str]]] = []
    model_name = _name(model.get("name") or "model")
    datasets: dict[str, str] = {}  # dataset name -> concept name
    for ds in model.get("datasets") or []:
        if not isinstance(ds, dict) or not ds.get("name"):
            continue
        raw = str(ds["name"])
        shown = _display(ds)
        datasets[raw] = shown
        fields = [f for f in ds.get("fields") or [] if isinstance(f, dict) and f.get("name")]
        source = _value(ds.get("source"))
        definition = _sentence(ds.get("description")) or f"Dataset {raw}."
        if source:
            definition += f" Source: {source}."
        keys = [str(k) for k in ds.get("primary_key") or []]
        if keys:
            definition += f" Primary key: {', '.join(_value(k) for k in keys)}."
        units.append(
            (
                PATH_SEP.join([model_name, shown]),
                concept_lines(
                    "entity",
                    shown,
                    definition,
                    [raw, source.rsplit(".", 1)[-1], *_synonyms(ds)],
                    [_display(f) for f in fields],
                ),
            )
        )
        for field in fields:
            fname = _display(field)
            lines = concept_lines(
                "attribute",
                fname,
                _field_definition(field, raw),
                [field["name"], field.get("label") or "", *_synonyms(field)],
            )
            lines.append(relation_line(("entity", shown), "has_attribute", ("attribute", fname)))
            units.append((PATH_SEP.join([model_name, shown, fname]), lines))
        for metric in ds.get("metrics") or []:
            if isinstance(metric, dict) and (made := _metric_units(metric, datasets, shown)):
                units.append((PATH_SEP.join([model_name, shown, made[0]]), made[1]))
    for metric in model.get("metrics") or []:
        if isinstance(metric, dict) and (made := _metric_units(metric, datasets, None)):
            units.append((PATH_SEP.join([model_name, "metrics", made[0]]), made[1]))
    for rel in model.get("relationships") or []:
        if not isinstance(rel, dict):
            continue
        source, target = datasets.get(str(rel.get("from"))), datasets.get(str(rel.get("to")))
        if not source or not target or source == target:
            continue
        label = _value(rel.get("name"))
        left = ", ".join(_value(c) for c in rel.get("from_columns") or [])
        right = ", ".join(_value(c) for c in rel.get("to_columns") or [])
        if left or right:
            label = f"{label} ({left} -> {right})".strip()
        units.append(
            (
                PATH_SEP.join([model_name, "relationships", _value(rel.get("name")) or "rel"]),
                [relation_line(("entity", source), "related_to", ("entity", target), label)],
            )
        )
    return units


def _ontology_units(doc: dict[str, Any]) -> list[tuple[str, list[str]]]:
    units: list[tuple[str, list[str]]] = []
    root = _name(doc.get("name") or "ontology")
    components = [c for c in doc["ontology"] if isinstance(c, dict) and c.get("concept")]
    kinds = {
        _name(c["concept"]): "attribute" if c.get("type") == "ValueType" else "entity"
        for c in components
    }
    for comp in components:
        name = _name(comp["concept"])
        kind = kinds[name]
        lines = concept_lines(kind, name, _sentence(comp.get("description")) or f"Concept {name}.")
        for parent in comp.get("extends") or []:
            if (pname := _name(parent)) in kinds and pname != name:
                lines.append(relation_line((kind, name), "is_a", (kinds[pname], pname)))
        for rel in comp.get("relationships") or []:
            if not isinstance(rel, dict):
                continue
            verbal = rel.get("verbalizes")
            label = _value(verbal[0] if isinstance(verbal, list) and verbal else verbal or "")
            label = label or _value(rel.get("name"))
            for role in rel.get("roles") or []:
                other = _name(role.get("concept") if isinstance(role, dict) else "")
                if other not in kinds or other == name:
                    continue
                predicate = "has_attribute" if kinds[other] == "attribute" else "related_to"
                lines.append(relation_line((kind, name), predicate, (kinds[other], other), label))
        units.append((PATH_SEP.join([root, name]), lines))
    return units


def _context_graph_units(doc: dict[str, Any]) -> list[tuple[str, list[str]]]:
    """A ``structured-context-source`` graph (tables, columns, joins, grains and the node
    and edge types of a document knowledge graph):

    * a Table with a ``source`` -> entity; a Column ``in`` it -> attribute
      (``<table> has_attribute <column label>``, the column name is a synonym);
    * ``joins`` -> ``<table> related_to <table>``, labelled with the key;
    * a grain (the business entity several tables describe) -> entity; its tables are
      ``part_of`` it and it ``belongs_to`` its parent grains;
    * a Value of a ``node_types`` table -> entity named by its file stem (label as
      synonym); a Value with ``sourceNodeType``/``targetNodeType`` (an edge type) ->
      ``<source> related_to <target>``, labelled with the edge type.

    Topics (tags and themes) and inferred join paths are not imported."""
    graph = doc["graph"]
    nodes = {n["id"]: n for n in graph["nodes"] if isinstance(n, dict) and n.get("id")}
    edges = [e for e in graph.get("edges") or [] if isinstance(e, dict)]
    root = title_of(doc, "graph")
    units: list[tuple[str, list[str]]] = []
    tables = {
        i: _name(n.get("label") or "")
        for i, n in nodes.items()
        if n.get("kind") == "Table" and n.get("source") and n.get("label")
    }
    columns: dict[str, list[dict[str, Any]]] = {}
    for e in edges:
        column = nodes.get(e.get("src"), {})
        if e.get("type") == "in" and e.get("dst") in tables and column.get("kind") == "Column":
            columns.setdefault(e["dst"], []).append(column)
    grains = {
        _name(g["name"]): g
        for g in graph.get("grains") or []
        if isinstance(g, dict) and g.get("name")
    }
    grain_names = {g: (f"{g} grain" if g in tables.values() else g) for g in grains}
    taken = {n.casefold() for n in [*tables.values(), *grain_names.values()]}

    def column_name(column: dict[str, Any]) -> str:
        """The column's label; with its physical name when the label alone is an entity's
        name (a column 회사 must not merge into the entity 회사)."""
        shown = _display_column(column)
        if shown.casefold() in taken and column.get("name"):
            return _name(f"{shown} - {_value(column['name'])}")
        return shown

    for grain, item in sorted(grains.items()):
        ids = ", ".join(_value(i) for i in item.get("identifiers") or [])
        names = ", ".join(_value(t) for t in item.get("tables") or [])
        definition = f"Business entity (grain) {grain}."
        if ids:
            definition += f" Identified by {ids}."
        if names:
            definition += f" Described by the tables {names}."
        lines = concept_lines("entity", grain_names[grain], definition)
        for parent in item.get("parents") or []:
            if (pname := _name(parent)) in grain_names and pname != grain:
                lines.append(
                    relation_line(
                        ("entity", grain_names[grain]), "belongs_to", ("entity", grain_names[pname])
                    )
                )
        units.append((PATH_SEP.join([root, "grains", grain]), lines))
    for table_id, table in sorted(tables.items(), key=lambda kv: kv[1]):
        node = nodes[table_id]
        cols = sorted(columns.get(table_id, []), key=lambda c: str(c.get("name") or ""))
        source = _value(node.get("source"))
        definition = _sentence(node.get("description")) or f"Table {table}."
        definition += f" Source: {source}."
        keys = ", ".join(_value(k) for k in node.get("primary_key") or [])
        if keys:
            definition += f" Primary key: {keys}."
        lines = concept_lines(
            "entity",
            table,
            definition,
            [source.rsplit(".", 1)[-1]],
            [column_name(c) for c in cols],
        )
        grain = _name(node.get("grain") or "")
        if grain in grain_names:
            lines.append(
                relation_line(("entity", table), "part_of", ("entity", grain_names[grain]))
            )
        units.append((PATH_SEP.join([root, table]), lines))
        for column in cols:
            cname = column_name(column)
            if not cname:
                continue
            where = f"Column {_value(column.get('name'))} of table {table}"
            if column.get("datatype"):
                where += f", datatype {_value(column['datatype'])}"
            definition = " ".join(
                x
                for x in (
                    _sentence(column.get("description") or column.get("desc")),
                    _sentence(column.get("purpose")),
                    where + ".",
                )
                if x
            )
            clines = concept_lines("attribute", cname, definition, [column.get("name") or ""])
            clines.append(relation_line(("entity", table), "has_attribute", ("attribute", cname)))
            units.append((PATH_SEP.join([root, table, cname]), clines))
    for e in edges:
        if e.get("type") == "joins" and e.get("src") in tables and e.get("dst") in tables:
            a, b = tables[e["src"]], tables[e["dst"]]
            if a == b:
                continue
            keys = ", ".join(_value(k) for k in e.get("keys") or [e.get("key") or ""] if k)
            units.append(
                (
                    PATH_SEP.join([root, "joins", f"{a} - {b}"]),
                    [relation_line(("entity", a), "related_to", ("entity", b), f"joins on {keys}")],
                )
            )

    # the node and edge types of a document knowledge graph, carried as Values
    def stem(value: dict[str, Any]) -> str:
        return _name(Path(str(value.get("path") or "")).stem)

    values = [n for n in nodes.values() if n.get("kind") == "Value" and n.get("path")]
    types = {stem(v): v for v in values if str(v.get("path")).startswith("node_types/") and stem(v)}
    # edge types by their ends: several between the same two node types are one relation
    # carrying every label, and one from a node type to itself goes into its definition
    # (the model has no self-relations)
    between: dict[tuple[str, str], list[str]] = {}
    for value in sorted(values, key=lambda v: str(v.get("path"))):
        attrs = value.get("attrs") if isinstance(value.get("attrs"), dict) else {}
        a, b = _name(attrs.get("sourceNodeType") or ""), _name(attrs.get("targetNodeType") or "")
        if a in types and b in types:
            label = f"{stem(value)}: {_value(value.get('label'))}".strip(": ")
            between.setdefault((a, b), []).append(label)
    for name, value in sorted(types.items()):
        label = _value(value.get("label"))
        definition = f"Node type {name}" + (f": {label}." if label else ".")
        if own := between.get((name, name)):
            definition += f" Relates to itself ({'; '.join(own)})."
        units.append(
            (
                PATH_SEP.join([root, "node types", name]),
                concept_lines("entity", name, definition, [label]),
            )
        )
    for (a, b), labels in sorted(between.items()):
        if a != b:
            units.append(
                (
                    PATH_SEP.join([root, "edge types", f"{a} - {b}"]),
                    [relation_line(("entity", a), "related_to", ("entity", b), "; ".join(labels))],
                )
            )
    return units


def _display_column(column: dict[str, Any]) -> str:
    return _name(column.get("label") or column.get("name") or "")


def units(doc: dict[str, Any]) -> list[tuple[str, list[str]]]:
    """Every ``(section path, fact lines)`` of *doc* (see the module docstring)."""
    if kind_of(doc) == "ontology":
        return _ontology_units(doc)
    if kind_of(doc) == "context_graph":
        return _context_graph_units(doc)
    return [u for model in _models(doc) for u in _semantic_model_units(model)]


def title_of(doc: dict[str, Any], fallback: str) -> str:
    if kind_of(doc) == "context_graph":
        models = doc["graph"].get("models")
        names = [_value(n) for n in models] if isinstance(models, dict) else []
        return ", ".join(names) or fallback
    if kind_of(doc) == "semantic_model" and "datasets" not in doc:
        names = [_value(m.get("name")) for m in _models(doc) if m.get("name")]
        return ", ".join(names) or fallback
    return _value(doc.get("name")) or fallback


def read_ossie(path: Path, text: str) -> Any:
    """*path* (already decoded as *text*) as a :class:`~ontology.unstructured.readers.Document`
    of fact-line sections; raises :class:`OssieFormatError`."""
    from ontology.unstructured.readers import MIME_TYPES, Document, Section

    doc = parse(text, suffix=path.suffix.lower())
    sections: list[Any] = []
    offset = 0
    for section_path, lines in units(doc):
        body = "\n".join(lines)
        sections.append(Section(section_path, None, body, offset))
        offset += len(body) + 2
    if not sections:
        raise OssieFormatError("the Ossie document defines no datasets or concepts")
    mime = MIME_TYPES.get(path.suffix.lower(), "application/yaml")
    return Document(title_of(doc, path.stem), path, mime, sections, engine=ENGINE)


# --- OKF glossary concepts (Markdown) ----------------------------------------------------


def _frontmatter(text: str) -> tuple[dict[str, Any], str] | None:
    if not text.startswith("---"):
        return None
    head, sep, body = text[3:].partition("\n---")
    if not sep:
        return None
    try:
        meta = yaml.safe_load(head)
    except yaml.YAMLError:
        return None
    return (meta, body.lstrip("-").lstrip("\n")) if isinstance(meta, dict) else None


def is_okf_index(text: str) -> bool:
    """An OKF ``index.md``: frontmatter with ``okf_version`` only. It lists links to the
    concept files and states nothing itself."""
    found = _frontmatter(text)
    return found is not None and set(found[0]) == {"okf_version"}


def _okf_sections(body: str) -> dict[str, str]:
    sections: dict[str, list[str]] = {}
    current: list[str] | None = None
    for line in body.splitlines():
        if line.startswith("## "):
            current = sections.setdefault(line[3:].strip().casefold(), [])
        elif current is not None:
            current.append(line)
    return {k: "\n".join(v).strip() for k, v in sections.items()}


def _okf_list(text: str) -> list[str]:
    inner = re.sub(r"^```[a-z]*\s*|\s*```$", "", text.strip())
    try:
        found = json.loads(inner)
        if isinstance(found, list):
            return [str(x) for x in found]
    except ValueError:
        pass
    return [m.group(1).strip() for m in re.finditer(r"^\s*[-*]\s+(.+)$", text, flags=re.M)]


def read_okf(path: Path, text: str) -> Any | None:
    """An OKF glossary concept file (frontmatter ``type: Business Term`` / ``Metric`` /
    ``Business Concept`` with a ``title``) as a one-concept :class:`Document`; ``None`` for
    any other Markdown, which is read as prose."""
    from ontology.unstructured.readers import MIME_TYPES, Document, Section

    found = _frontmatter(text)
    if found is None:
        return None
    meta, body = found
    kind = OKF_CONCEPT_TYPES.get(str(meta.get("type") or "").strip().casefold())
    name = _name(meta.get("title") or "")
    if kind is None or not name:
        return None
    sections = _okf_sections(body)

    def pick(headings: frozenset[str]) -> str:
        found = next((sections[h] for h in sections if h in headings and sections[h]), "")
        # a fenced block (```text ... ```) is the bundle's layout, not part of the wording
        return re.sub(r"^```[\w-]*\s*|\s*```$", "", found.strip()).strip()

    definition = " ".join(
        x
        for x in (
            _sentence(meta.get("description")),
            _sentence(pick(OKF_MEANING_HEADINGS)),
            f"Formula: {_value(pick(OKF_FORMULA_HEADINGS))}" if pick(OKF_FORMULA_HEADINGS) else "",
        )
        if x
    )
    synonyms = [s for h in sections if h in OKF_SYNONYM_HEADINGS for s in _okf_list(sections[h])]
    lines = concept_lines(kind, name, definition or f"Glossary term {name}.", synonyms)
    return Document(
        name,
        path,
        MIME_TYPES.get(path.suffix.lower(), "text/markdown"),
        [Section(name, None, "\n".join(lines), 0)],
        engine=ENGINE,
    )


# --- chunk text -> extraction -----------------------------------------------------------


def extract_chunk(text: str) -> ValidatedExtraction:
    """The concepts and relations the fact lines of one chunk state. Deterministic; a line
    that is not a fact line (a heading the chunker added) is ignored. Evidence is the
    definition when the chunk holds it verbatim, else the fact line itself."""
    concepts: dict[str, ValidatedConcept] = {}
    relations: dict[tuple[str, str, str], ValidatedRelation] = {}

    def quote_for(line: str, name: str, preferred: str = "") -> tuple[str, bool]:
        for candidate in (preferred[:MAX_EVIDENCE_CHARS], line[:MAX_EVIDENCE_CHARS]):
            if candidate and evidence_verified(candidate, text, name):
                return candidate, True
        return line[:MAX_EVIDENCE_CHARS], False

    def concept(kind: str, name: str, line: str, definition: str = "") -> ValidatedConcept | None:
        name = clean_name(name)
        if not name or kind not in KINDS:
            return None
        key = name.casefold()
        found = concepts.get(key)
        if found is None:
            quote, verified = quote_for(line, name, definition)
            found = concepts[key] = ValidatedConcept(
                name=name,
                name_en="",
                kind=kind,
                definition=definition,
                synonyms=[],
                attributes=[],
                evidence=quote,
                evidence_verified=verified,
            )
        elif definition and not found.definition:
            # the defining line came after a relation line that only named the concept
            found.kind, found.definition = kind, definition
            found.evidence, found.evidence_verified = quote_for(line, name, definition)
        return found

    def extend(values: list[str], raw: str, exclude: str = "") -> None:
        seen = {v.casefold() for v in values} | {exclude.casefold()}
        for item in raw.split(LIST_SEP.strip()):
            item = clean_name(item)
            if item and item.casefold() not in seen:
                seen.add(item.casefold())
                values.append(item)

    for raw_line in text.splitlines():
        line = raw_line.strip()
        parts = line.split(SEP)
        head = parts[0]
        if head == "concept" and len(parts) >= 3:
            concept(parts[1], parts[2], line, SEP.join(parts[3:]).strip())
        elif head in ("synonyms", "attributes") and len(parts) == 3:
            # the concept line may sit in the previous chunk; a list alone defines nothing
            owner = concepts.get(clean_name(parts[1]).casefold())
            if owner is not None:
                target = owner.synonyms if head == "synonyms" else owner.attributes
                extend(target, parts[2], owner.name if head == "synonyms" else "")
        elif head == "relation" and len(parts) >= 6:
            skind, subject, predicate, okind, obj = parts[1:6]
            if predicate not in PREDICATES:
                continue
            s, o = concept(skind, subject, line), concept(okind, obj, line)
            if s is None or o is None or s.name == o.name:
                continue
            key = (s.name, predicate, o.name)
            if key not in relations:
                relations[key] = ValidatedRelation(
                    subject=s.name,
                    predicate=predicate,
                    object=o.name,
                    label=SEP.join(parts[6:]).strip(),
                    evidence=line[:MAX_EVIDENCE_CHARS],
                    evidence_verified=evidence_verified(line[:MAX_EVIDENCE_CHARS], text),
                )
    return ValidatedExtraction(list(concepts.values()), list(relations.values()))
