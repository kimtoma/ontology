# SPDX-License-Identifier: MIT
"""Invariant 1: Ontology only ever names (and so creates or drops) ``ontology`` or
``ontology_src_<a-z0-9_>`` databases of at most 63 bytes."""

from __future__ import annotations

import ast
import itertools
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from ontology import config
from ontology.store.db import SLUG_RE, validate_new_slug, validate_slug
from ontology.structured.pipeline import SOURCE_NAME_RE, SourceError, validate_source_name

PACKAGE = Path(__file__).resolve().parents[2] / "ontology"
_ORACLE = re.compile(r"ontology(_src_[a-z0-9_]+)?")


def oracle(name: str) -> bool:
    return _ORACLE.fullmatch(name) is not None and len(name.encode("utf-8")) <= 63


def accepted(fn, *args) -> bool:
    try:
        fn(*args)
    except ValueError:
        return False
    return True


_DBISH = st.one_of(
    st.text(max_size=70),
    st.from_regex(r"ontology(_src_[a-z0-9_]{0,60})?.?", fullmatch=True),
    st.text(st.sampled_from("ontlgy_src0Aé\n-"), max_size=20).map(lambda s: "ontology" + s),
)


@given(_DBISH)
@example("ontology\n")
@example("ontology_src_" + "a" * 50)
@example("ontology_src_" + "a" * 51)
@example("ontology_src_é")
@example("ONTOLOGY")
def test_validate_pg_database_name_matches_the_oracle(name):
    assert accepted(config.validate_pg_database_name, name) == oracle(name)


@given(_DBISH, st.sampled_from(["ontology", "ontology_src_a", "ontology_x"]))
def test_catalog_and_source_guards_refine_the_rule(name, catalog):
    if accepted(config.validate_catalog_database_name, name):
        assert oracle(name) and not name.startswith(config.SOURCE_DB_PREFIX)
    settings = SimpleNamespace(postgres_database=catalog)
    if accepted(config.assert_source_database, settings, name):
        assert oracle(name) and name.startswith(config.SOURCE_DB_PREFIX) and name != catalog


def test_exhaustive_short_strings_over_a_small_alphabet():
    """Every suffix of ``ontology`` up to 4 characters over an alphabet that covers each
    branch of the rule (valid tail, separator, upper case, non-ASCII, newline, dash)."""
    alphabet = "_sa0Aé\n-"
    count = 0
    for n in range(5):
        for tail in itertools.product(alphabet, repeat=n):
            for name in ("ontology" + "".join(tail), "ontology_src" + "".join(tail)):
                count += 1
                assert accepted(config.validate_pg_database_name, name) == oracle(name), name
    assert count > 9000


_SLUG = st.from_regex(SLUG_RE.pattern.strip("^$"), fullmatch=True)
_NAME = st.from_regex(SOURCE_NAME_RE.pattern.strip("^$"), fullmatch=True)


@given(st.one_of(st.none(), _SLUG), _NAME)
def test_every_valid_source_name_maps_to_a_valid_database(slug, name):
    try:
        validate_source_name(name, slug)
    except SourceError:
        return
    db = config.source_database_name(name, slug)
    assert oracle(db) and db.startswith(config.SOURCE_DB_PREFIX)


@pytest.mark.parametrize(
    ("name", "slug"),
    [("cd__ef", "ab"), ("_x", "ab"), ("x_", "ab"), ("ab__x", None), ("_x", None)],
)
def test_creation_refuses_names_that_make_database_names_ambiguous(name, slug):
    """The former counterexamples (docs/INVARIANTS.md #1): ``("cd__ef", "ab")`` vs
    ``("ef", "ab--cd")``, ``("_x", "ab")`` vs ``("x", "ab-")`` and the default project's
    ``ab__x`` vs project ``ab``'s ``x``. New names and slugs can no longer spell them;
    existing rows keep their names (``pipeline.add_source`` still refuses a database
    another source already uses)."""
    with pytest.raises(SourceError, match="__|start or end with _"):
        validate_source_name(name, slug)


@pytest.mark.parametrize("slug", ["ab--cd", "ab-", "a-b-"])
def test_new_slugs_refuse_double_and_trailing_dashes(slug):
    assert validate_slug(slug) == slug  # an existing project keeps working
    with pytest.raises(ValueError, match="'--'|end with '-'"):
        validate_new_slug(slug)


def _new_slug_ok(slug):
    return accepted(validate_new_slug, slug)


_NEW_SLUG = st.from_regex(r"[a-z][a-z0-9-]{1,23}", fullmatch=True).filter(_new_slug_ok) | (
    st.sampled_from(["ab", "ab-cd", "a-b-c", "ab0", "x9"])
)
_NEW_NAME = st.text(st.sampled_from("ab_0"), min_size=1, max_size=12) | _NAME


@given(st.one_of(st.none(), _NEW_SLUG), _NEW_NAME, st.one_of(st.none(), _NEW_SLUG), _NEW_NAME)
@example(None, "ab__x", "ab", "x")
@example("ab", "cd__ef", "ab--cd", "ef")
@example("ab", "_x", "ab-", "x")
def test_source_database_names_are_injective_under_the_creation_rules(s1, n1, s2, n2):
    for slug, name in ((s1, n1), (s2, n2)):
        if slug is not None and not _new_slug_ok(slug):
            return
        if not accepted(validate_source_name, name, slug):
            return
    if (s1, n1) != (s2, n2):
        assert config.source_database_name(n1, s1) != config.source_database_name(n2, s2)


def test_registration_refuses_a_colliding_database(tmp_path):
    """The guard kept for sources registered before the creation rule (their names are
    never re-validated) and for a project renamed onto such a database: a second source
    whose database name equals another's is refused at registration (SQLite store, no
    Postgres)."""
    from ontology.store.db import Store
    from ontology.structured import pipeline

    data = tmp_path / "files"
    data.mkdir()
    (data / "t.csv").write_text("a,b\n1,2\n", encoding="utf-8")
    store = Store(tmp_path / "ontology.db")
    store.create_project("ab", name="AB")
    legacy = pipeline.add_source(store, str(data), name="legacy")
    with store._conn() as conn:  # a row written before names with "__" were refused
        conn.execute(
            "UPDATE sources SET name = 'ab__x', pg_database = 'ontology_src_ab__x' WHERE id = ?",
            (legacy.id,),
        )
    project = store.project("ab")
    with pytest.raises(SourceError, match="already registered"):
        pipeline.add_source(project, str(data), name="x")


def _functions(tree: ast.AST):
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            yield node


_DDL = re.compile(r"\b(create|drop)\s+database\b", re.I)
_VALIDATORS = {"validate_pg_database_name", "assert_source_database"}


def test_every_create_or_drop_database_is_guarded_by_a_validator():
    sites = []
    for path in sorted(PACKAGE.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for fn in _functions(tree):
            texts = [
                n.value
                for n in ast.walk(fn)
                if isinstance(n, ast.Constant) and isinstance(n.value, str)
            ]
            ddl = [t for t in texts if _DDL.search(t) and not t.startswith(("lease", "#"))]
            if not ddl:
                continue
            calls = {
                (c.func.id if isinstance(c.func, ast.Name) else getattr(c.func, "attr", ""))
                for c in ast.walk(fn)
                if isinstance(c, ast.Call)
            }
            sites.append((path.relative_to(PACKAGE.parent).as_posix(), fn.name))
            assert calls & _VALIDATORS, f"{path}:{fn.lineno} {fn.name} runs {ddl} unguarded"
    # the scan is not vacuous: the four known sites are found
    names = {name for _, name in sites}
    assert {"setup_database", "ensure_database"} <= names
    assert sum(1 for p, _ in sites if p.endswith("structured/remove.py")) >= 2, sites
