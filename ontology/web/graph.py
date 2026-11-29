# SPDX-License-Identifier: MIT
"""The UI graph view of the unified ontology (``GET /api/ontology/graph``).

Built from the same :class:`~ontology.ontology.model.MergedOntology` the exporters write,
so the page and the files never disagree. Compared with the GraphML writer the view is
condensed for reading: object properties become direct domain -> range edges (no property
nodes), datatype properties stay on their class (``attributes``), documents and evidence
stay out (they are on the concept detail panel).

Layers:
- ``structured``: Term classes and the semantic-FK edges between them.
- ``documents``: document classes and individuals, document relations, ``is_a`` axioms.
- ``aligned``: the alignment links (folded concept -> Term ``same``; broader / narrower /
  related axioms) plus both endpoints of each.
- ``all``: everything.

``evidence=True`` adds the evidence layer after the node cap (document nodes never count against
it and only ground nodes that survived it): one ``document`` node per document that grounds a
shown node and one ``evidence`` edge node -> document (``count`` = evidence rows). Every node
carries ``evidence_count``; alignment edges carry ``relation`` (same / broader / narrower /
related). ``ONTOLOGY_GRAPH_MAX_NODES`` overrides the node cap.

Node ``origin``: ``structured`` (a Term), ``document`` (a document concept, folded or
not), ``aligned`` (a Term joined to documents: a folded ``same`` concept or an alignment
axiom).
"""

from __future__ import annotations

import os
from typing import Any

from ontology.ontology.model import MergedOntology

LAYERS: tuple[str, ...] = ("all", "structured", "documents", "aligned")
#: Largest node count sent to the browser (Cytoscape's cose layout gets slow beyond this).
MAX_NODES = 1500


def max_nodes_from_env() -> int:
    """``ONTOLOGY_GRAPH_MAX_NODES`` (positive int) or :data:`MAX_NODES`."""
    try:
        value = int(os.environ.get("ONTOLOGY_GRAPH_MAX_NODES", "") or MAX_NODES)
    except ValueError:
        return MAX_NODES
    return value if value > 0 else MAX_NODES


def _node(
    local: str, label: str, type_: str, source: str, kind: str, origin: str, **extra: Any
) -> dict[str, Any]:
    return {
        "id": local,
        "label": label or local,
        "type": type_,
        "source": source,
        "kind": kind,
        "origin": origin,
        **{k: v for k, v in extra.items() if v},
    }


def to_view(
    model: MergedOntology, layer: str = "all", *, evidence: bool = False, max_nodes: int = MAX_NODES
) -> dict[str, Any]:
    if layer not in LAYERS:
        raise ValueError(f"layer must be one of {', '.join(LAYERS)}")
    nodes: dict[str, dict[str, Any]] = {}
    attrs: dict[str, list[str]] = {}
    aligned = model.aligned_terms()
    for p in model.properties.values():
        if p.kind == "datatype" and p.source != "vocabulary":
            attrs.setdefault(p.domain, []).append(p.label)
    for c in model.classes.values():
        nodes[c.local] = _node(
            c.local,
            c.label,
            "class",
            c.structured_source or c.documents_source,
            c.kind or ("term" if c.source == "structured" else ""),
            model.origin(c.local, aligned),
            metric="Metric" in c.extra_types,
            synonyms=c.alt_labels[:12],
            definition=(c.definitions[0] if c.definitions else c.comment)[:400],
            tables=c.tables,
            attributes=sorted(attrs.get(c.local, []))[:30],
            enriched_by=c.documents_source if c.source == "structured" else "",
            concept_ids=c.concept_ids,
            evidence_count=len(set(c.derived_from)),
        )
    for i in model.individuals.values():
        nodes[i.local] = _node(
            i.local,
            i.label,
            "individual",
            i.documents_source,
            i.kind,
            "document",
            individual_type=i.type,
            definition=i.comment[:400],
            synonyms=i.alt_labels[:12],
            concept_ids=[i.local.removeprefix("concept-")],
            evidence_count=len(set(i.derived_from)),
        )
    for m in model.merges:
        term = model.classes.get(m.term_local)
        nodes[m.concept_local] = _node(
            m.concept_local,
            m.concept_name,
            "concept",
            term.documents_source if term else "",
            m.concept_kind,
            "document",
            folded_into=m.term_local,
            concept_ids=[m.concept_local.removeprefix("concept-")],
            evidence_count=len(set(m.derived_from)),
        )
    grounds: dict[str, list[str]] = {}  # node -> evidence locals
    for c in model.classes.values():
        grounds[c.local] = c.derived_from
    for i in model.individuals.values():
        grounds[i.local] = i.derived_from
    for m in model.merges:
        grounds[m.concept_local] = m.derived_from

    edges: list[dict[str, Any]] = []
    for p in model.properties.values():
        if p.kind != "object" or p.source == "vocabulary":
            continue
        # the relation's own endpoints: an individual's domain/range is only its type
        source, target = p.subject_node or p.domain, p.object_node or p.range
        if source not in nodes or target not in nodes:
            continue
        layer_of = "structured" if p.source == "semantic_fk" else "documents"
        edges.append(
            {
                "id": p.local,
                "source": source,
                "target": target,
                "type": p.source,
                "label": p.predicate or p.label,
                "title": p.label,
                "layer": layer_of,
            }
        )
    for a in model.axioms:
        edge = {
            "id": f"ax-{a.subject}-{a.kind}-{a.object}",
            "source": a.subject,
            "target": a.object,
            "type": a.kind,
            "label": "subClassOf" if a.kind == "subclass_of" else "related",
            "layer": "aligned" if a.source == "alignment" else "documents",
            "confidence": a.confidence,
        }
        if a.source == "alignment":  # narrower: Term ⊑ concept; broader: concept ⊑ Term
            subject = model.classes.get(a.subject)
            edge["relation"] = (
                "related"
                if a.kind == "related"
                else "narrower"
                if subject is not None and subject.source == "structured"
                else "broader"
            )
        edges.append(edge)
    for m in model.merges:
        edges.append(
            {
                "id": f"same-{m.concept_local}",
                "source": m.concept_local,
                "target": m.term_local,
                "type": "aligned_same",
                "label": "same",
                "layer": "aligned",
                "confidence": m.confidence,
                "relation": "same",
            }
        )

    def node_layer(n: dict[str, Any]) -> str:
        if n["type"] == "concept":
            return "aligned"
        return "documents" if n["origin"] == "document" else "structured"

    if layer == "all":
        keep_edges = [dict(e) for e in edges]
        keep = set(nodes)
    else:
        keep_edges = [dict(e) for e in edges if e["layer"] == layer]
        keep = {k for k, n in nodes.items() if node_layer(n) == layer and layer != "aligned"}
        for e in keep_edges:
            keep.update((e["source"], e["target"]))
    out_nodes = [{**nodes[k], "layer": node_layer(nodes[k])} for k in nodes if k in keep]
    out_edges = [e for e in keep_edges if e["source"] in keep and e["target"] in keep]
    total_nodes = len(out_nodes)
    truncated = total_nodes > max_nodes
    if truncated:  # keep the best-connected nodes
        degree: dict[str, int] = {}
        for e in out_edges:
            for end in (e["source"], e["target"]):
                degree[end] = degree.get(end, 0) + 1
        ranked = sorted(out_nodes, key=lambda n: (-degree.get(n["id"], 0), n["label"]))
        kept = {n["id"] for n in ranked[:max_nodes]}
        out_nodes = [n for n in out_nodes if n["id"] in kept]
        out_edges = [e for e in out_edges if e["source"] in kept and e["target"] in kept]
    if evidence:  # after the cap: only for nodes that survived it, never counted against it
        shown = [n["id"] for n in out_nodes]
        docs_seen: dict[str, None] = {}
        for node_id in shown:
            per_doc: dict[str, int] = {}
            for ev in dict.fromkeys(grounds.get(node_id, [])):
                row = model.evidence.get(ev)
                if row is not None and row.document in model.documents:
                    per_doc[row.document] = per_doc.get(row.document, 0) + 1
            for doc_local, count in per_doc.items():
                docs_seen.setdefault(doc_local)
                out_edges.append(
                    {
                        "id": f"ev-{node_id}-{doc_local}",
                        "source": node_id,
                        "target": doc_local,
                        "type": "evidence",
                        "label": "evidence",
                        "layer": "evidence",
                        "count": count,
                    }
                )
        for doc_local in docs_seen:
            d = model.documents[doc_local]
            out_nodes.append(
                {
                    **_node(
                        doc_local,
                        d.title or d.path.rsplit("/", 1)[-1],
                        "document",
                        d.source,
                        "document",
                        "document",
                        path=d.path.rsplit("/", 1)[-1],
                    ),
                    "layer": "evidence",
                }
            )
    seen: dict[str, int] = {}
    for e in out_edges:  # axioms can repeat (same subject/kind/object from two sources)
        n = seen.get(e["id"], 0)
        seen[e["id"]] = n + 1
        if n:
            e["id"] = f"{e['id']}~{n}"
    origins: dict[str, int] = {}
    for n in out_nodes:
        if n["layer"] != "evidence":
            origins[n["origin"]] = origins.get(n["origin"], 0) + 1
    return {
        "name": model.name,
        "layer": layer,
        "structured_sources": model.structured_sources,
        "documents_sources": model.documents_sources,
        "nodes": out_nodes,
        "edges": out_edges,
        "counts": {
            "nodes": len(out_nodes),
            "edges": len(out_edges),
            "total_nodes": total_nodes,
            "origins": dict(sorted(origins.items())),
        },
        "truncated": truncated,
    }


# --- neighbourhood (Explore beyond the node cap) and the mind map tree ------------------------

#: The relation chips of the graph page (``ui/src/lib/graph-explore.ts`` ``RelKind``).
REL_KINDS: tuple[str, ...] = ("document", "related", "isa", "fk", "same", "evidence")
DEFAULT_RELS: frozenset[str] = frozenset(REL_KINDS) - {"evidence"}
MAX_DEPTH = 3
#: Most nodes one neighbourhood response holds (``limit`` default and ceiling).
NEIGHBORHOOD_LIMIT = MAX_NODES
NEIGHBORHOOD_MAX_LIMIT = 5000
TREE_GROUPS: tuple[str, ...] = ("source", "term", "isa")
#: Children one tree branch holds; the rest are only counted (``hidden``). The page shows 25
#: of them at a time, so this only keeps a pathological branch from bloating the response.
TREE_MAX_CHILDREN = 2000
#: The order of the kind branches under a source (unknown kinds follow, by name).
KIND_ORDER: tuple[str, ...] = ("term", "entity", "metric", "attribute", "process", "rule", "other")
#: Term grouping: the alignment links first.
_REL_ORDER = {"same": 0, "isa": 1, "related": 2, "fk": 3, "document": 4}


def rel_kind(edge: dict[str, Any]) -> str:
    """The relation chip of an edge (mirrors ``relKind`` in the UI)."""
    t, rel = edge["type"], edge.get("relation")
    if t == "evidence":
        return "evidence"
    if t == "semantic_fk":
        return "fk"
    if t == "aligned_same" or rel == "same":
        return "same"
    if t == "subclass_of" or rel in ("broader", "narrower"):
        return "isa"
    if t == "related" or rel == "related":
        return "related"
    return "document"


def parse_rels(value: str | None) -> frozenset[str]:
    """``rel=a,b`` of the API (``None`` = the page's default chips); ValueError on a bad one."""
    if value is None:
        return DEFAULT_RELS
    rels = frozenset(r for r in (p.strip() for p in value.split(",")) if r)
    bad = sorted(rels - set(REL_KINDS))
    if bad:
        raise ValueError(f"unknown relation {bad[0]!r}; use {', '.join(REL_KINDS)}")
    return rels


def _whole(model: MergedOntology, *, evidence: bool) -> dict[str, Any]:
    """Every node and edge, no cap."""
    return to_view(model, "all", evidence=evidence, max_nodes=10**9)


def _degrees(view: dict[str, Any]) -> dict[str, int]:
    """Concept links per node (evidence links do not count), as the page counts them."""
    ids = {n["id"] for n in view["nodes"]}
    out: dict[str, int] = {}
    for e in view["edges"]:
        s, t = e["source"], e["target"]
        if s == t or s not in ids or t not in ids or e["type"] == "evidence":
            continue
        out[s] = out.get(s, 0) + 1
        out[t] = out.get(t, 0) + 1
    return out


def neighborhood(
    model: MergedOntology,
    node_id: str,
    *,
    depth: int = 1,
    rels: frozenset[str] | set[str] = DEFAULT_RELS,
    limit: int = NEIGHBORHOOD_LIMIT,
) -> dict[str, Any]:
    """Every node within *depth* links of *node_id* over the *rels* relations, from the whole
    ontology (no :data:`MAX_NODES` cap), nearest first and at most *limit* nodes (``truncated``
    when more were in reach). Same node/edge shape as :func:`to_view`; each node also carries
    ``degree``, its concept links in the whole graph (the page ranks neighbours by it).
    KeyError for an unknown node."""
    rels = frozenset(rels)
    view = _whole(model, evidence="evidence" in rels)
    nodes = {n["id"]: n for n in view["nodes"]}
    if node_id not in nodes:
        raise KeyError(node_id)
    degree = _degrees(view)
    adj: dict[str, list[str]] = {}
    edges = [
        e
        for e in view["edges"]
        if e["source"] != e["target"]
        and e["source"] in nodes
        and e["target"] in nodes
        and rel_kind(e) in rels
    ]
    for e in edges:
        adj.setdefault(e["source"], []).append(e["target"])
        adj.setdefault(e["target"], []).append(e["source"])
    order = lambda i: (-degree.get(i, 0), nodes[i]["label"], i)  # noqa: E731
    hops = {node_id: 0}
    frontier = [node_id]
    truncated = False
    for d in range(1, max(1, min(MAX_DEPTH, depth)) + 1):
        fresh = sorted({o for i in frontier for o in adj.get(i, ()) if o not in hops}, key=order)
        room = limit - len(hops)
        if len(fresh) > room:
            truncated = True
            fresh = fresh[: max(0, room)]
        for o in fresh:
            hops[o] = d
        frontier = fresh
        if truncated or not frontier:
            break
    out_nodes = [{**nodes[i], "degree": degree.get(i, 0)} for i in hops]
    out_edges = [e for e in edges if e["source"] in hops and e["target"] in hops]
    origins: dict[str, int] = {}
    for n in out_nodes:
        if n["layer"] != "evidence":
            origins[n["origin"]] = origins.get(n["origin"], 0) + 1
    return {
        "name": view["name"],
        "layer": "all",
        "structured_sources": view["structured_sources"],
        "documents_sources": view["documents_sources"],
        "center": node_id,
        "depth": depth,
        "rels": [r for r in REL_KINDS if r in rels],
        "nodes": out_nodes,
        "edges": out_edges,
        "counts": {
            "nodes": len(out_nodes),
            "edges": len(out_edges),
            "total_nodes": len(nodes),
            "origins": dict(sorted(origins.items())),
        },
        "truncated": truncated,
        "limit": limit,
    }


def graph_tree(model: MergedOntology, group: str = "source") -> dict[str, Any]:
    """The mind map hierarchy of the whole ontology (no node cap).

    ``group``:
    - ``source``: data source -> concept kind -> concept;
    - ``term``: Term -> linked concepts (alignment links first, ``rel`` = the relation chip)
      -> the documents that ground each; then the concepts linked to no Term (``unlinked``);
    - ``isa``: broader -> narrower (``subclass_of``; a concept with several broader ones shows
      under each, a cycle once), then the concepts in no is-a link (``flat``).

    Each tree node: ``id`` (unique in the tree), ``label``, ``count`` (distinct concepts
    below it), ``children`` (left out on a leaf), ``hidden`` (children over
    :data:`TREE_MAX_CHILDREN`, counted only). A concept carries ``ref`` (its graph node id),
    ``type``, ``kind``, ``origin``, ``source``; a grouping branch carries ``group``
    (``root|source|kind|unlinked|flat``) and ``key`` (the source or kind name)."""
    if group not in TREE_GROUPS:
        raise ValueError(f"group must be one of {', '.join(TREE_GROUPS)}")
    view = _whole(model, evidence=group == "term")
    nodes = {n["id"]: n for n in view["nodes"]}
    degree = _degrees(view)
    order = lambda i: (-degree.get(i, 0), nodes[i]["label"], i)  # noqa: E731
    concepts = sorted((i for i, n in nodes.items() if n["type"] != "document"), key=order)

    def leaf(tree_id: str, ref: str, **extra: Any) -> dict[str, Any]:
        n = nodes[ref]
        return {
            "id": tree_id,
            "ref": ref,
            "label": n["label"],
            "type": n["type"],
            "kind": n["kind"] or "other",
            "origin": n["origin"],
            "source": n["source"],
            **extra,
        }

    def branch(tree_id: str, label: str, group_: str, key: str = "") -> dict[str, Any]:
        out: dict[str, Any] = {"id": tree_id, "label": label, "group": group_, "children": []}
        if key or group_ in ("source", "kind"):
            out["key"] = key
        return out

    root = branch("root", view["name"] or "ontology", "root")
    if group == "source":
        by: dict[str, dict[str, list[str]]] = {}
        for i in concepts:
            n = nodes[i]
            by.setdefault(n["source"] or "", {}).setdefault(n["kind"] or "other", []).append(i)
        rank = {k: r for r, k in enumerate(KIND_ORDER)}
        for src in sorted(by):
            s = branch(f"s:{src}", src, "source", src)
            for kind in sorted(by[src], key=lambda k: (rank.get(k, len(rank)), k)):
                k = branch(f"s:{src}>k:{kind}", kind, "kind", kind)
                k["children"] = [leaf(f"s:{src}>k:{kind}>{i}", i) for i in by[src][kind]]
                s["children"].append(k)
            root["children"].append(s)
    elif group == "term":
        adj: dict[str, dict[str, str]] = {}  # node -> neighbour -> relation chip
        docs: dict[str, list[str]] = {}
        for e in view["edges"]:
            s, t = e["source"], e["target"]
            if s == t or s not in nodes or t not in nodes:
                continue
            rel = rel_kind(e)
            if rel == "evidence":
                docs.setdefault(s, []).append(t)
                continue
            for a, b in ((s, t), (t, s)):
                have = adj.setdefault(a, {}).get(b)
                if have is None or _REL_ORDER[rel] < _REL_ORDER[have]:
                    adj[a][b] = rel
        terms = [
            i
            for i in concepts
            if nodes[i]["type"] == "class" and nodes[i]["origin"] in ("structured", "aligned")
        ]
        linked = set(terms)
        for term in terms:
            t_node = leaf(f"t:{term}", term, children=[])
            near = adj.get(term, {})
            for other in sorted(near, key=lambda o: (_REL_ORDER[near[o]], *order(o))):
                linked.add(other)
                c_node = leaf(f"t:{term}>{other}", other, rel=near[other])
                grounds = sorted(set(docs.get(other, [])), key=lambda d: (nodes[d]["label"], d))
                if grounds:
                    c_node["children"] = [leaf(f"t:{term}>{other}>{d}", d) for d in grounds]
                t_node["children"].append(c_node)
            root["children"].append(t_node)
        rest = [i for i in concepts if i not in linked]
        if rest:
            u = branch("t:~unlinked", "", "unlinked")
            u["children"] = [leaf(f"t:~unlinked>{i}", i) for i in rest]
            root["children"].append(u)
    else:
        parents: dict[str, set[str]] = {}
        kids: dict[str, list[str]] = {}
        for e in view["edges"]:
            s, t = e["source"], e["target"]
            if e["type"] != "subclass_of" or s == t or s not in nodes or t not in nodes:
                continue
            if t in parents.get(s, set()):
                continue  # the same axiom from two sources
            parents.setdefault(s, set()).add(t)
            kids.setdefault(t, []).append(s)
        placed: set[str] = set()

        def grow(node_id: str, path: str, seen: frozenset[str]) -> dict[str, Any]:
            placed.add(node_id)
            out = leaf(f"{path}{node_id}", node_id)
            below = [k for k in sorted(set(kids.get(node_id, [])), key=order) if k not in seen]
            if below:
                out["children"] = [grow(k, f"{path}{node_id}>", seen | {k}) for k in below]
            return out

        tops = [i for i in concepts if i in kids and i not in parents]
        for top in tops:
            root["children"].append(grow(top, "i:", frozenset({top})))
        for i in concepts:  # a cycle has no top: start it at its best-connected member
            if i in kids and i not in placed:
                root["children"].append(grow(i, "i:", frozenset({i})))
        flat = [i for i in concepts if i not in parents and i not in kids]
        if flat:
            f = branch("i:~flat", "", "flat")
            f["children"] = [leaf(f"i:~flat>{i}", i) for i in flat]
            root["children"].append(f)

    def finish(n: dict[str, Any]) -> set[str]:
        children = n.get("children")
        if children is None:
            return set()
        if not children and "ref" in n:
            del n["children"]
            n["count"] = 0
            return set()
        refs: set[str] = set()
        for ch in children:
            refs |= finish(ch)
            if "ref" in ch:
                refs.add(ch["ref"])
        if len(children) > TREE_MAX_CHILDREN:
            n["hidden"] = len(children) - TREE_MAX_CHILDREN
            del children[TREE_MAX_CHILDREN:]
        n["count"] = len(refs)
        return refs

    def leaves(n: dict[str, Any]) -> None:
        for ch in n.get("children", []):
            if "children" not in ch:
                ch.setdefault("count", 0)
            leaves(ch)

    finish(root)
    leaves(root)
    return root
