# SPDX-License-Identifier: MIT
"""The alignment judge prompt names candidates t1..tN, never by engine Term id."""

import json

from ontology.unstructured import align as al
from ontology.unstructured import prompts
from ontology.unstructured.schemas import AlignmentVerdict

TERMS = [
    al.TermInfo("11111111-1111-4111-8111-111111111111", "Contract", "계약"),
    al.TermInfo("22222222-2222-4222-8222-222222222222", "Customer", "고객"),
]


def _judge_answering(term_id: str, seen: list):
    def judge(concept, candidates):
        seen.append(candidates)
        return AlignmentVerdict(term_id=term_id, relation="same", confidence=0.9, rationale="ok")

    return judge


def test_the_prompt_payload_has_positional_ids_and_no_term_id():
    seen: list = []
    al.judge_concept(_judge_answering("t2", seen), al.ConceptInfo("c", "고객", "entity"), TERMS)
    assert [c["id"] for c in seen[0]] == ["t1", "t2"]
    assert "1111" not in json.dumps(seen[0]) and "2222" not in json.dumps(seen[0])
    assert seen[0][0]["name"] == "Contract"


def test_the_answer_is_mapped_back_to_the_term_id():
    verdict = al.judge_concept(
        _judge_answering(" T2 ", []), al.ConceptInfo("c", "고객", "entity"), TERMS
    )
    assert verdict.term_id == TERMS[1].id and verdict.relation == "same"


def test_an_unknown_id_is_no_match():
    for given in ("t3", "t0", "x", "Customer", "999"):
        verdict = al.judge_concept(
            _judge_answering(given, []), al.ConceptInfo("c", "고객", "entity"), TERMS
        )
        assert verdict.term_id == "" and verdict.relation == "none", given


def test_a_none_answer_stays_none():
    verdict = al.judge_concept(_judge_answering("", []), al.ConceptInfo("c", "x", "entity"), TERMS)
    assert verdict.term_id == ""


def test_the_prompt_version_was_bumped():
    assert int(prompts.ALIGN_PROMPT_VERSION.split()[0]) >= 3
