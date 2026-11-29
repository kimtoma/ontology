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
from ontology.store.db import SLUG_RE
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


def test_source_database_names_are_not_injective():
    """A counterexample (docs/INVARIANTS.md): the ``__`` separator also occurs inside
    slugs (``-`` -> ``_``) and names. Not fixed in the name function (it would rename
    existing databases); ``pipeline.add_source`` refuses a database another source of any
    project already uses (``source_for_database``), so no two sources share one."""
    assert config.source_database_name("cd__ef", "ab") == config.source_database_name(
        "ef", "ab--cd"
    )
    assert config.source_database_name("_x", "ab") == config.source_database_name("x", "ab-")
    assert config.source_database_name("ab__x") == config.source_database_name("x", "ab")


def test_registration_refuses_a_colliding_database(tmp_path):
    """The guard that makes the collision harmless: a second source whose database name
    equals another project's is refused at registration (SQLite store, no Postgres)."""
    from ontology.store.db import Store
    from ontology.structured import pipeline

    data = tmp_path / "files"
    data.mkdir()
    (data / "t.csv").write_text("a,b\n1,2\n", encoding="utf-8")
    store = Store(tmp_path / "ontology.db")
    store.create_project("ab", name="AB")
    pipeline.add_source(store, str(data), name="ab__x")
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
