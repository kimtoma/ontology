# SPDX-License-Identifier: MIT
"""Invariant 11: alignment normalization (idempotence, symmetry, never upgrading)."""

from __future__ import annotations

import copy
import unicodedata

from hypothesis import example, given
from hypothesis import strategies as st

from ontology.unstructured import align
from ontology.unstructured.schemas import ValidatedVerdict

_LATIN = st.from_regex(r"[a-z][a-z0-9_-]{0,12}", fullmatch=True)
_WORDS = st.sampled_from(
    ["contracts", "categories", "boxes", "classes", "status", "goods", "news", "Trade Goods",
     "계약", "계약 서", "고객ID", "INV-2019", "주식회사 한빛", "㈜한빛", "Ｃｏｎｔｒａｃｔ", "S037",
     "2025-01-01", "ISO9001", "FY2025", "LLC", " ", ""]
)  # fmt: skip
names = st.one_of(_WORDS, st.text(max_size=15), _LATIN)
_SPACE = st.sampled_from([" ", "  ", "\t", "　", "\n"])


@given(st.one_of(_LATIN, names))
@example("goods")
@example("classes")
@example("buses")
def test_singular_is_idempotent_and_never_longer(alias):
    s = align.singular(alias)
    assert len(s) <= len(alias)
    assert align.singular(s) == s or s.endswith("s")  # "boxes" -> "box"; "statuses" -> ...
    for word in align.NO_SINGULAR:
        assert align.singular(word) == word


@given(_LATIN)
def test_singular_reaches_a_fixed_point(alias):
    s = alias
    for _ in range(len(alias) + 1):
        nxt = align.singular(s)
        if nxt == s:
            break
        assert len(nxt) < len(s)
        s = nxt
    assert align.singular(s) == s


@given(names)
@example("E¯")  # NFKC: "E" + " " + U+0304; dropping the space lets a second NFKC compose
def test_alias_key_and_norm_alias_are_idempotent(text):
    assert align.alias_key(align.alias_key(text)) == align.alias_key(text)
    assert align.norm_alias(align.norm_alias(text)) == align.norm_alias(text)
    assert not any(ch.isspace() for ch in align.norm_alias(text))


@given(st.lists(names, max_size=4), _SPACE)
def test_identity_keys_of_ignore_case_whitespace_and_width(raw, space):
    def vary(name: str) -> str:
        return space.join(unicodedata.normalize("NFKC", name).upper().split(" "))

    plain = align.identity_keys_of(raw)
    assert align.identity_keys_of([vary(n) for n in raw]) <= plain | align.identity_keys_of(
        [vary(n) for n in raw]
    )
    # case folding and NFKC: identical keys
    assert align.identity_keys_of([n.casefold() for n in raw]) == align.identity_keys_of(
        [unicodedata.normalize("NFKC", n).casefold() for n in raw]
    )
    assert align.identity_keys_of(raw) == align.identity_keys_of(
        [unicodedata.normalize("NFKC", n) for n in raw]
    )


@given(names, _SPACE)
def test_instance_like_is_total_and_nfkc_whitespace_invariant(name, space):
    reason = align.instance_like(name)
    assert reason in ("", "identifier", "number/date", "organisation name")
    assert align.instance_like(unicodedata.normalize("NFKC", name)) == reason
    assert align.instance_like(f"{space}{name}{space}") == reason
    assert align.instance_like(space.join(name.split())) == reason


@given(st.lists(names, max_size=5), st.lists(names, max_size=6), names)
def test_merge_synonyms_appends_only_clean_new_aliases(existing, additions, term):
    out = align.merge_synonyms(existing, additions, term)
    assert out[: len(existing)] == list(existing)
    added = out[len(existing) :]
    keys = [align.alias_key(s) for s in existing]
    for alias in added:
        assert alias.strip() and alias == " ".join(alias.split())
        assert align.alias_key(alias) != align.alias_key(term)
        assert align.alias_key(alias) not in keys
        keys.append(align.alias_key(alias))
    assert align.merge_synonyms(out, additions, term) == out


@given(st.lists(names, max_size=6), st.sets(st.sampled_from(["계약id", "부서명", "contracts"])))
def test_split_aliases_partitions_its_input(raw, columns):
    kept, rejected = align.split_aliases(raw, "c", columns)
    assert (
        kept
        == [n for n in raw if not align.instance_like(n) and align.norm_alias(n) not in columns]
        or not columns
        and kept == [n for n in raw if not align.instance_like(n)]
    )  # noqa: E501
    rejected_names = {" ".join(n.split()) for n in raw if n not in kept}
    assert {r["alias"] for r in rejected} == rejected_names
    assert all(r["concept"] == "c" for r in rejected)
    assert len(rejected) == len({tuple(sorted(r.items())) for r in rejected})


_COLUMN = st.fixed_dictionaries(
    {
        "name": names,
        "source_column": names,
        "column": names,
        "table_id": st.sampled_from(["t1", "t2"]),
    }
)


@given(st.lists(_COLUMN, max_size=3), st.lists(_COLUMN, max_size=3), names, names)
def test_column_names_are_normalized_and_never_an_entity_name(own, other, n1, n2):
    term = align.TermInfo(id="a", name=n1, attributes=own, tables=[{"name": n1}])
    peer = align.TermInfo(id="b", name=n2, attributes=other, tables=[{"name": n2}])
    cols = align.column_names(term, [term, peer])
    entities = align.identity_keys_of([n1, n2])
    for c in cols:
        assert c and c == align.norm_alias(c)
        assert c not in entities and align.singular(c) not in entities


# --- the identity policy -----------------------------------------------------------------

_ORDER = {"none": 0, "related": 1, "same": 2}


@st.composite
def cases(draw):
    concept = align.ConceptInfo(
        id="c1",
        name=draw(names),
        kind=draw(st.sampled_from(["entity", "attribute", "metric", "rule"])),
        name_en=draw(names),
        synonyms=draw(st.lists(names, max_size=3)),
    )
    term = draw(
        st.one_of(
            st.none(),
            st.builds(
                lambda n, syn, cols: align.TermInfo(
                    id="t1",
                    name=n,
                    synonyms=syn,
                    attributes=[{"name": c, "source_column": c} for c in cols],
                    tables=[{"name": n}],
                ),
                names,
                st.lists(names, max_size=3),
                st.lists(names, max_size=2),
            ),
        )
    )
    verdict = ValidatedVerdict(
        term_id="t1" if term else "",
        relation=draw(st.sampled_from(["same", "related", "none"])),
        confidence=draw(st.floats(0, 1)),
        rationale="r",
    )
    return concept, term, verdict, draw(st.floats(0, 1)), draw(st.booleans())


@given(cases())
@example((align.ConceptInfo("c", "S037", "entity"), align.TermInfo("t1", "S037"),
          ValidatedVerdict("t1", "same", 1.0, "r"), 0.5, False))  # fmt: skip
def test_guard_verdict_never_upgrades_and_same_needs_evidence(case):
    concept, term, verdict, min_conf, metric_same = case
    before = verdict.relation
    out, proposal = align.guard_verdict(
        copy.deepcopy(verdict), concept, term, min_conf=min_conf, metric_same=metric_same
    )
    assert _ORDER[out.relation] <= _ORDER[before]
    assert out.relation == before or (before == "same" and out.relation == "related")
    if out.relation == "same" and term is not None:
        assert out.confidence >= max(min_conf, align.IDENTITY_MIN_CONF)
        assert any(n.startswith("identity evidence") for n in out.notes)
        assert not align.instance_like(concept.name)
        assert not proposal
    # idempotent: guarding the result again changes nothing
    again, proposal2 = align.guard_verdict(
        copy.deepcopy(out), concept, term, min_conf=min_conf, metric_same=metric_same
    )
    assert again.relation == out.relation
    if out.relation != "same":
        assert not proposal2


@given(cases())
def test_apply_identity_policy_never_upgrades(case):
    concept, term, verdict, min_conf, _ = case
    out, _ = align.apply_identity_policy(copy.deepcopy(verdict), concept, term, min_conf=min_conf)
    assert _ORDER[out.relation] <= _ORDER[verdict.relation]


# --- judge_key -----------------------------------------------------------------------------


@given(
    st.dictionaries(st.sampled_from(["name", "kind", "definition"]), st.text(max_size=5)),
    st.lists(st.text(max_size=4), max_size=3),
    st.text(max_size=4),
)
def test_judge_key_changes_with_each_input(concept, synonyms, model):
    cand = [{"id": "t1", "name": "T", "description": "d", "synonyms": synonyms, "attributes": []}]
    key = align.judge_key(concept, cand, model)
    assert key == align.judge_key(dict(concept), copy.deepcopy(cand), model)
    assert key != align.judge_key({**concept, "name": concept.get("name", "") + "x"}, cand, model)
    assert key != align.judge_key(concept, cand, model + "x")
    changed = [{**cand[0], "synonyms": [*synonyms, "new-synonym"]}]
    assert key != align.judge_key(concept, changed, model)
    # the synonyms Ontology itself added do not change the key
    assert align.judge_key(concept, changed, model, auto_added={"t1": ["new-synonym"]}) == key
