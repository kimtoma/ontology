# SPDX-License-Identifier: MIT
"""A first version of a concept's definition, drafted by the chat model for a person to
edit (``POST /api/review/df:<concept id>/draft``).

The model sees only what the ontology already holds about the concept: its name, kind and
synonyms, the text it has now, its relations to other concepts and its evidence quotes.
The draft is never saved by itself: it goes back to the review card, and only the text a
person accepts becomes a ``definition`` decision (``store/decisions.py``).
"""

from __future__ import annotations

from typing import Any

from ontology.ontology.model import MergedOntology
from ontology.store.decisions import DEFINITION_MAX_CHARS

MAX_RELATIONS = 20
MAX_QUOTES = 5
SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "definition": {"type": "string"},
        # false: the facts do not say what the concept means; the draft only restates them
        "grounded": {"type": "boolean"},
    },
    "required": ["definition", "grounded"],
    "additionalProperties": False,
}
SYSTEM = (
    "You write the definition of one concept of a business ontology for a domain expert "
    "to review. Use only the facts given below: never add a number, a rule, a unit or a "
    "purpose they do not state. One or two plain sentences that say what the concept is, "
    "not where it is stored: leave out table and column names unless the meaning depends "
    "on them. Write in Korean when the facts are mostly Korean, else in the language of "
    "the facts. If the facts do not say what the concept means, write the most that can "
    "honestly be said from its name and relations and set grounded to false. The "
    "definition is the sentence itself: never mention the facts, the evidence, node types "
    "or what is missing in it."
)


def facts(model: MergedOntology, node: str, concept: dict[str, Any], quotes: list[str]) -> str:
    """What the ontology holds about *concept* (its node local *node*), as plain lines."""
    lines = [f"Name: {concept.get('name', '')}", f"Kind: {concept.get('kind', '')}"]
    cls = model.classes.get(node)
    if cls is not None and cls.alt_labels:
        lines.append("Synonyms: " + ", ".join(cls.alt_labels[:12]))
    if concept.get("definition"):
        lines.append(f"Current text: {concept['definition']}")

    def label(local: str) -> str:
        found = model.classes.get(local) or model.individuals.get(local)
        return found.label if found is not None else ""

    related: list[str] = []
    for p in model.properties.values():
        if p.source == "vocabulary":
            continue
        if p.value_concept == node and label(p.domain):
            related.append(f"is an attribute of {label(p.domain)}")
        elif p.domain == node and p.value_concept and label(p.value_concept):
            related.append(f"has attribute {label(p.value_concept)}")
        elif p.kind == "object" and node in (p.domain, p.range):
            other = label(p.range if p.domain == node else p.domain)
            if other:
                verb = p.predicate or p.label
                related.append(
                    f"{verb} {other}" if p.domain == node else f"{other} {verb} this concept"
                )
    if related:
        lines.append("Relations: " + "; ".join(list(dict.fromkeys(related))[:MAX_RELATIONS]))
    for quote in quotes[:MAX_QUOTES]:
        lines.append(f"Evidence: {quote}")
    return "\n".join(lines)


async def draft(
    llm: Any, model: MergedOntology, node: str, concept: dict[str, Any], quotes: list[str]
) -> dict[str, Any]:
    """``{"text", "grounded", "provider", "model"}`` for *concept*; raises the LLM's own
    error (``playground.llm.LLMError``) when the provider fails."""
    messages = [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": facts(model, node, concept, quotes)},
    ]
    found = await llm.structured(messages, SCHEMA, "concept_definition")
    text = " ".join(str((found or {}).get("definition") or "").split())[:DEFINITION_MAX_CHARS]
    return {
        "text": text,
        "grounded": bool((found or {}).get("grounded")),
        "provider": llm.provider,
        "model": llm.model,
    }
