# SPDX-License-Identifier: MIT
"""Read-only claim check: is a statement supported by the ontology's own evidence?

1. **Retrieval** (deterministic, one served revision): the concepts whose name or synonym
   the statement mentions (plus the ids the caller names), at most :data:`MAX_CONCEPTS`;
   their relations (:data:`MAX_RELATIONS`, context only) and their evidence quotes
   (:data:`MAX_EVIDENCE`, taken one per concept in turn), each with a stable id ``E1``..``En``
   that maps to a real stored quote, its document (title, sha256), page and ``verified``
   flag, and the concept's trust status (:mod:`ontology.ontology.trust`).
2. **One model judgment**, only when retrieval found concepts *and* evidence: strict JSON
   ``{verdict, citations, explanation}`` (:class:`Judgment`), asked through a *judge*
   callable the caller supplies (the service's chat provider, so the LLM response cache and
   the provider setting apply). The prompt (``unstructured/prompts.py``) treats the claim
   and the retrieved text as untrusted data.
3. **Fail closed**: the result is ``not_found`` with a ``reason`` when the model errored or
   answered off schema (``model_error``), cited an id that was not retrieved or only
   unverified quotes (``unverifiable_citation``), or gave a verdict without citing anything
   (``no_citation``). ``not_found`` without a model call has reason ``no_match`` (nothing
   retrieved) or ``no_evidence`` (concepts, but no quote to cite). ``stale``: the verdict
   was supported/contradicted, but every cited quote comes from a source that changed since
   the revision was built (``basis.stale_sources``).

Nothing is written. The model never decides which evidence exists: it can only pick ids from
the retrieved set, and a citation is returned only as the stored quote.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ontology.ontology import trust
from ontology.ontology.model import MergedOntology
from ontology.unstructured import prompts

logger = logging.getLogger("ontology.verify")

MAX_STATEMENT_CHARS = 500
MAX_CONCEPT_IDS = 10
MAX_CONCEPTS = 8
MAX_RELATIONS = 20
MAX_EVIDENCE = 24
MAX_QUOTE_CHARS = 600
MAX_EXPLANATION_CHARS = 400
#: model attempts (a retry shows the model why its previous answer was refused)
ATTEMPTS = 2

SUPPORTED, CONTRADICTED, NOT_FOUND, STALE = "supported", "contradicted", "not_found", "stale"
VERDICTS = (SUPPORTED, CONTRADICTED, NOT_FOUND, STALE)

REASONS = (
    "no_match",
    "no_evidence",
    "model_error",
    "model_not_allowed",
    "unverifiable_citation",
    "no_citation",
    "stale_sources",
)

CONCEPT_ID_RE = re.compile(r"^(term|concept)-[a-z0-9_-]{1,100}$")

#: the JSON schema the model must answer with (:class:`Judgment` validates it again)
JUDGMENT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "verdict": {"type": "string", "enum": [SUPPORTED, CONTRADICTED, NOT_FOUND]},
        "citations": {"type": "array", "items": {"type": "string"}},
        "explanation": {"type": "string"},
    },
    "required": ["verdict", "citations", "explanation"],
    "additionalProperties": False,
}

_NO_EXPLANATION = {
    "no_match": "No concept in the ontology matches the claim.",
    "no_evidence": "The matching concepts have no evidence quote to check the claim against.",
    "model_error": "The claim could not be judged: the model failed or answered off format.",
    "model_not_allowed": (
        "The claim could not be judged: the project's data grade is above the limit for the "
        "external model and no internal model is set."
    ),
    "unverifiable_citation": "The model's answer cited evidence that cannot be verified.",
    "no_citation": "The model's answer cited no evidence, so it is not accepted.",
}

#: Korean particles stripped from a word before it is compared with concept names
_PARTICLES = (
    "에서",
    "으로",
    "까지",
    "부터",
    "에게",
    "은",
    "는",
    "이",
    "가",
    "을",
    "를",
    "의",
    "에",
    "로",
    "과",
    "와",
    "도",
    "만",
)
_WORD_RE = re.compile(r"[0-9A-Za-z가-힣_-]+")
_NAME_SPLIT_RE = re.compile(r"[\s_\-·/]+")


class VerifyError(Exception):
    """A request the claim check refuses (``status`` is its HTTP status)."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


class JudgeError(Exception):
    """The judge could not answer. ``retryable``: the answer came but did not fit the schema
    (asking again with the problem shown may help); else the provider failed."""

    def __init__(self, code: str, retryable: bool = False) -> None:
        super().__init__(code)
        self.code, self.retryable = code, retryable


class Judgment(BaseModel):
    """The model's answer."""

    model_config = ConfigDict(extra="forbid")

    verdict: Literal["supported", "contradicted", "not_found"]
    citations: list[str] = Field(max_length=MAX_EVIDENCE)
    explanation: str = Field(max_length=MAX_EXPLANATION_CHARS)


#: ``judge(messages, schema, name)`` -> the parsed JSON answer; raises :class:`JudgeError`
Judge = Callable[[list[dict[str, str]], dict[str, Any], str], Any]


@dataclass
class Evidence:
    id: str
    concept: str  # label of the first retrieved concept it grounds
    quote: str
    document: str
    sha256: str
    page: int | None
    verified: bool
    status: str
    source: str  # the source (name) of the document, for staleness
    #: who confirmed the concept this quote grounds (:mod:`ontology.ontology.verified`)
    human_verified: dict[str, Any] | None = None

    @property
    def confirmed(self) -> bool:
        """A person confirmed the concept and the confirmation still holds."""
        return bool(self.human_verified) and not self.human_verified.get("stale")  # type: ignore[union-attr]

    def citation(self) -> dict[str, Any]:
        out = {
            "id": self.id,
            "concept": self.concept,
            "quote": self.quote,
            "document": self.document,
            "sha256": self.sha256,
            "page": self.page,
            "verified": self.verified,
            "status": self.status,
        }
        shown = _display_name(self.concept)
        if shown != self.concept:
            out["concept_display_name"] = shown
        out["human_verified"] = self.human_verified
        return out

    def prompt_entry(self, *, weigh: bool = True) -> dict[str, Any]:
        out: dict[str, Any] = {
            "id": self.id,
            "concept": self.concept,
            "document": self.document,
            "verified": self.verified,
            "quote": self.quote,
        }
        if weigh and self.confirmed:  # only then: a prompt without confirmed quotes is unchanged
            out["confirmed_by_person"] = True
        if self.page is not None:
            out["page"] = self.page
        return out


@dataclass
class Retrieval:
    concepts: list[dict[str, Any]] = field(default_factory=list)  # id, label, kind, status
    relations: list[dict[str, Any]] = field(default_factory=list)
    evidence: list[Evidence] = field(default_factory=list)
    #: concept id -> who confirmed it (kept out of ``concepts``: that list is prompt text)
    marks: dict[str, dict[str, Any]] = field(default_factory=dict)


#: ``marks(local)`` -> the ``human_verified`` mark of a concept, or None;
#: as ``quote_marks``: the mark of one evidence row, by its local
Marks = Callable[[str], "dict[str, Any] | None"]

# --- validation --------------------------------------------------------------------------


def clean_statement(statement: Any) -> str:
    if not isinstance(statement, str):
        raise VerifyError(400, "invalid_statement", "statement must be a string")
    text = statement.strip()
    if not 1 <= len(text) <= MAX_STATEMENT_CHARS:
        raise VerifyError(
            400,
            "invalid_statement",
            f"statement must be 1 to {MAX_STATEMENT_CHARS} characters",
        )
    return text


def clean_concept_ids(ids: Iterable[Any] | None) -> list[str]:
    out: list[str] = []
    for raw in ids or []:
        if not isinstance(raw, str) or not CONCEPT_ID_RE.fullmatch(raw):
            raise VerifyError(400, "invalid_concept_id", f"invalid concept id {str(raw)[:80]!r}")
        if raw not in out:
            out.append(raw)
    if len(out) > MAX_CONCEPT_IDS:
        raise VerifyError(
            400, "too_many_concepts", f"at most {MAX_CONCEPT_IDS} concept ids may be given"
        )
    return out


# --- retrieval ---------------------------------------------------------------------------


def _strip_particle(word: str) -> str:
    for p in _PARTICLES:
        if word.endswith(p) and len(word) - len(p) >= 2:
            return word[: -len(p)]
    return word


def _score(item: dict[str, Any], folded: str, words: set[str]) -> int:
    """How strongly *item* (a concept index entry) is mentioned: the length of its longest
    name or synonym found in the statement, or of the word that equals one."""
    best = 0
    for name in [item["name"], *(item.get("synonyms") or [])]:
        n = str(name).casefold().strip()
        if len(n) < 2:
            continue
        if n in folded:
            best = max(best, len(n))
        elif n in words:
            best = max(best, len(n))
        else:
            # a word of the statement inside the name ("계약" in "계약금액"): weaker
            for w in words:
                if len(w) >= 3 and w in n:
                    best = max(best, len(w) // 2)
            # every word of a name of several words is in the statement, each possibly with
            # a particle or an ending ("신규 계약 승인 제한" in "신규 계약의 승인이 제한된다")
            parts = _NAME_SPLIT_RE.split(n)
            if len(parts) >= 2 and all(
                len(t) >= 2 and (t in words or any(w.startswith(t) for w in words)) for t in parts
            ):
                best = max(best, sum(len(t) for t in parts))
    return best


def _words(statement: str) -> set[str]:
    """The words of *statement*, each also without its particle."""
    words: set[str] = set()
    for w in _WORD_RE.findall(statement.casefold()):
        words.add(w)
        words.add(_strip_particle(w))
    return words


def match_concepts(items: Sequence[dict[str, Any]], statement: str) -> list[dict[str, Any]]:
    """The index entries *statement* mentions, strongest first (ties: Terms first, then by
    name, so the order is stable)."""
    folded = statement.casefold()
    words = _words(statement)
    scored = [(s, i) for i in items if (s := _score(i, folded, words)) > 0]
    scored.sort(key=lambda p: (-p[0], p[1]["kind"] != "term", p[1]["name"], p[1]["id"]))
    return [i for _, i in scored]


def _evidence_ranker(model: MergedOntology, statement: str) -> Callable[[list[str]], list[str]]:
    """Orders a concept's evidence locals for *statement*: the quotes that share the most
    with it first (so a hub concept's one relevant quote is not cut by the cap), a
    verbatim-checked quote before an unchecked one, otherwise the stored order."""
    words = {w for w in (_strip_particle(x) for x in _words(statement)) if len(w) >= 2}

    def closeness(local: str) -> tuple[int, bool]:
        row = model.evidence.get(local)
        if row is None:
            return (0, True)
        quote = row.quote.casefold()
        return (-sum(len(w) for w in words if w in quote), not row.verified)

    def rank(locals_: list[str]) -> list[str]:
        return sorted(locals_, key=closeness)  # stable: ties keep the stored order

    return rank


def retrieve(
    model: MergedOntology,
    index: Any,
    confirmed: frozenset[str],
    statement: str,
    concept_ids: Sequence[str] = (),
    marks: Marks | None = None,
    *,
    weigh: bool = True,
    quote_marks: Marks | None = None,
) -> Retrieval:
    """The concepts, relations and evidence the claim is checked against (deterministic).
    *marks* says who confirmed a concept; *quote_marks* who confirmed the document concept
    an evidence row belongs to (a quote is never marked through a Term it was folded
    into: :meth:`ontology.ontology.verified.VerifiedState.of_quote`). With *weigh*, the
    quotes of confirmed concepts are taken (and numbered) first, round by round; the
    concepts and the relations are listed as without it, so a confirmed concept takes no
    relation slot from another. Without *weigh* the retrieval is the unweighted one."""
    from ontology.web.concepts import concept_detail

    chosen: list[dict[str, Any]] = []
    for cid in concept_ids:
        item = index.by_id.get(cid)
        if item is None:
            raise VerifyError(404, "unknown_concept", f"unknown concept {cid!r}")
        chosen.append(item)
    given = {c["id"] for c in chosen}
    # concepts of the same name (one document read from two files) share a slot: the first
    # keeps it and takes the quotes of the others
    by_name = {c["name"].casefold().strip(): c["id"] for c in reversed(chosen)}
    folded_grounds: dict[str, list[str]] = {}
    for item in match_concepts(index.items, statement):
        if item["id"] in given:
            continue
        key = item["name"].casefold().strip()
        if key in by_name:
            folded_grounds.setdefault(by_name[key], []).extend(trust.grounds(model, item["id"]))
            continue
        by_name[key] = item["id"]
        chosen.append(item)
    grounds_of = {
        c["id"]: list(
            dict.fromkeys([*trust.grounds(model, c["id"]), *folded_grounds.get(c["id"], [])])
        )
        for c in chosen
    }
    if len(chosen) > MAX_CONCEPTS:
        # slots are short: a concept all of whose quotes an earlier one already brings (a
        # Term and the document concept merged into it) leaves its slot to the next one
        kept, covered = [], set()
        for c in chosen:
            own = grounds_of[c["id"]]
            if c["id"] not in given and own and covered.issuperset(own):
                continue
            kept.append(c)
            covered.update(own)
        chosen = kept
    chosen = chosen[:MAX_CONCEPTS]
    ranked = _evidence_ranker(model, statement)

    out = Retrieval()
    if marks is not None:
        for c in chosen:
            mark = marks(c["id"])
            if mark is not None:
                out.marks[c["id"]] = mark
    per_concept: list[tuple[dict[str, Any], str, list[str]]] = []
    seen_relations: set[str] = set()
    for item in chosen:
        status = trust.concept_status(model, item["id"], confirmed)
        out.concepts.append(
            {"id": item["id"], "label": item["name"], "kind": item["kind"], "status": status}
        )
        detail = concept_detail(model, item["id"], index) or {}
        for rel in detail.get("relations") or []:
            if len(out.relations) >= MAX_RELATIONS or rel["id"] in seen_relations:
                continue
            seen_relations.add(rel["id"])
            subject, other = item["name"], rel.get("other_label") or rel.get("other") or ""
            out.relations.append(
                {
                    "id": f"R{len(out.relations) + 1}",
                    "from": subject if rel["direction"] == "out" else other,
                    "predicate": rel.get("predicate") or rel.get("label") or "",
                    "to": other if rel["direction"] == "out" else subject,
                }
            )
        per_concept.append((item, status, ranked(grounds_of[item["id"]])))
    held = {cid for cid, m in out.marks.items() if not m.get("stale")}
    if held and weigh:  # stable: the order inside each group is kept
        per_concept.sort(key=lambda entry: entry[0]["id"] not in held)

    taken: dict[str, Evidence] = {}
    quotes: set[str] = set()
    depth = 0
    while len(out.evidence) < MAX_EVIDENCE and any(depth < len(g) for _, _, g in per_concept):
        for item, status, grounds in per_concept:
            if depth >= len(grounds) or len(out.evidence) >= MAX_EVIDENCE:
                continue
            local = grounds[depth]
            row = model.evidence.get(local)
            if row is None or local in taken:
                continue
            text = " ".join(row.quote.split()).casefold()
            if text in quotes:  # the same sentence from another copy of the document
                continue
            quotes.add(text)
            doc = model.documents.get(row.document)
            ev = Evidence(
                id=f"E{len(out.evidence) + 1}",
                concept=item["name"],
                quote=" ".join(row.quote.split())[:MAX_QUOTE_CHARS],
                document=doc.title if doc else "",
                sha256=doc.sha256 if doc else "",
                page=row.page,
                verified=bool(row.verified),
                status=status,
                source=doc.source if doc else "",
                human_verified=quote_marks(local) if quote_marks is not None else None,
            )
            taken[local] = ev
            out.evidence.append(ev)
        depth += 1
    return out


# --- the judgment ------------------------------------------------------------------------


def _ask(judge: Judge, messages: list[dict[str, str]]) -> Judgment:
    """The model's validated :class:`Judgment`, asking again (at most :data:`ATTEMPTS`
    times) when an answer did not fit; :class:`JudgeError` when none did."""
    problem = ""
    for attempt in range(ATTEMPTS):
        asked = messages
        if problem:
            asked = [
                *messages,
                {
                    "role": "user",
                    "content": "Your previous answer was refused: "
                    f"{problem[:200]}. Answer again with only the JSON object.",
                },
            ]
        try:
            raw = judge(asked, JUDGMENT_SCHEMA, "ClaimVerdict")
        except JudgeError as exc:
            if not exc.retryable or attempt == ATTEMPTS - 1:
                raise
            problem = "the answer was not a valid JSON object of the required shape"
            continue
        try:
            return Judgment.model_validate(raw)
        except ValidationError as exc:
            problem = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors())
    raise JudgeError("invalid_answer", retryable=True)


def _display_name(label: str) -> str:
    """*label* without the table qualifier the engine appends to a Term name that is
    already in use (``Contract (ontology_src_….public.contracts)``); the stored label is
    what lookups and queries take, this is what a reader is shown."""
    from ontology.playground.suggest import display_name

    return display_name(label)


def _concept_ref(concept: dict[str, Any]) -> dict[str, Any]:
    out = {"id": concept["id"], "label": concept["label"]}
    shown = _display_name(concept["label"])
    if shown != concept["label"]:
        out["display_name"] = shown
    out["status"] = concept["status"]
    return out


def evidence_summary(cited: Sequence[Evidence]) -> dict[str, Any]:
    """``{total, confirmed, basis}`` of the cited quotes: ``confirmed`` when every one
    grounds a concept a person confirmed, ``mixed`` when some do, ``model`` when none
    does. The verdict itself is always the model's reading of them."""
    total = len(cited)
    confirmed = sum(1 for e in cited if e.confirmed)
    basis = "confirmed" if total and confirmed == total else "mixed" if confirmed else "model"
    return {"total": total, "confirmed": confirmed, "basis": basis}


def _result(
    verdict: str,
    explanation: str,
    retrieval: Retrieval,
    basis: dict[str, Any],
    *,
    revision: int | None,
    cited: Sequence[Evidence] = (),
    model_called: bool,
    reason: str | None = None,
    weigh: bool = True,
    **extra: Any,
) -> dict[str, Any]:
    # with the weighting on, the quotes of concepts a person confirmed first
    shown = sorted(cited, key=lambda e: not e.confirmed) if weigh else list(cited)
    out: dict[str, Any] = {
        "revision": revision,
        "verdict": verdict,
        "explanation": explanation,
        "citations": [e.citation() for e in shown],
        "evidence_basis": evidence_summary(cited),
        "concepts": [
            {**_concept_ref(c), "human_verified": retrieval.marks.get(c["id"])}
            for c in retrieval.concepts
        ],
        "retrieved": {
            "concepts": len(retrieval.concepts),
            "relations": len(retrieval.relations),
            "evidence": len(retrieval.evidence),
        },
        "basis": basis,
        "model_called": model_called,
        "prompt_version": prompts.VERIFY_PROMPT_VERSION,
    }
    if reason:
        out["reason"] = reason
    out.update(extra)
    return out


def check_claim(
    model: MergedOntology,
    index: Any,
    confirmed: frozenset[str],
    basis: dict[str, Any],
    statement: str,
    concept_ids: Sequence[str],
    judge: Judge,
    *,
    revision: int | None,
    marks: Marks | None = None,
    weigh: bool = True,
    quote_marks: Marks | None = None,
) -> dict[str, Any]:
    """The verdict on *statement* (already cleaned, see :func:`clean_statement`) over the
    served model; see the module docstring for the shape and the fail-closed rules.
    *marks*: who confirmed a concept (:meth:`ontology.ontology.verified.VerifiedState.of_local`);
    *quote_marks*: who confirmed the concept an evidence row belongs to
    (:meth:`~ontology.ontology.verified.VerifiedState.of_quote`). With *weigh* the confirmed
    quotes come first and the model is told which quotes a person confirmed and to prefer
    them when quotes disagree; without it the marks are only reported and the retrieval,
    the prompt and the order of the citations are the unweighted ones."""
    retrieval = retrieve(
        model, index, confirmed, statement, concept_ids, marks, weigh=weigh, quote_marks=quote_marks
    )

    def refuse(reason: str, called: bool) -> dict[str, Any]:
        return _result(
            NOT_FOUND,
            _NO_EXPLANATION[reason],
            retrieval,
            basis,
            revision=revision,
            model_called=called,
            reason=reason,
        )

    if not retrieval.concepts:
        return refuse("no_match", False)
    if not retrieval.evidence:
        return refuse("no_evidence", False)

    messages = [
        {"role": "system", "content": prompts.VERIFY_SYSTEM_PROMPT},
        {
            "role": "user",
            "content": prompts.verify_message(
                statement,
                retrieval.concepts,
                retrieval.relations,
                [e.prompt_entry(weigh=weigh) for e in retrieval.evidence],
            )
            # only with confirmed quotes: every other prompt stays byte-identical
            + (
                prompts.VERIFY_CONFIRMED_NOTE
                if weigh and any(e.confirmed for e in retrieval.evidence)
                else ""
            ),
        },
    ]
    try:
        judgment = _ask(judge, messages)
    except JudgeError as exc:
        logger.warning("claim check: model error (%s)", exc.code)
        if exc.code == "model_not_allowed":  # grade routing refused the call: no model ran
            return refuse("model_not_allowed", False)
        return refuse("model_error", True)

    if judgment.verdict == NOT_FOUND:
        return _result(
            NOT_FOUND, judgment.explanation, retrieval, basis, revision=revision, model_called=True
        )
    by_id = {e.id: e for e in retrieval.evidence}
    ids = list(dict.fromkeys(judgment.citations))
    if not ids:
        return refuse("no_citation", True)
    if any(i not in by_id for i in ids):
        return refuse("unverifiable_citation", True)
    cited = [by_id[i] for i in ids]
    if not any(e.verified for e in cited):
        return refuse("unverifiable_citation", True)

    stale = set(basis.get("stale_sources") or [])
    if stale and all(e.source in stale for e in cited):
        return _result(
            STALE,
            judgment.explanation,
            retrieval,
            basis,
            revision=revision,
            cited=cited,
            model_called=True,
            weigh=weigh,
            reason="stale_sources",
            judged=judgment.verdict,
        )
    return _result(
        judgment.verdict,
        judgment.explanation,
        retrieval,
        basis,
        revision=revision,
        cited=cited,
        model_called=True,
        weigh=weigh,
    )
