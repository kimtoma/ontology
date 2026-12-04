# SPDX-License-Identifier: MIT
"""Every model call declares its data grade: project/source grade helpers, the playground
client header, the routes that call the router, builds and the SQL scope, and the refusal of
external embeddings above the ceiling."""

from __future__ import annotations

import dataclasses

import pytest

from ontology import model_route
from ontology.config import Settings
from ontology.engine import jobs
from ontology.model_route import GRADE_HEADER, embedding_allowed, project_grade, scoped_grade
from ontology.playground.llm import LLMError, RouterLLM, graded, llm_for
from ontology.store.db import Store
from tests.test_build import add_documents, add_structured, env, run  # noqa: F401
from tests.test_eval import API, CLAIM, _set, _wait, svc  # noqa: F401
from tests.test_model_routing import INTERNAL
from tests.test_verify import _tool


def _on(settings: Settings, **kw) -> Settings:
    return dataclasses.replace(
        settings,
        external_max_grade="S",
        internal_chat_model="local-model",
        internal_base_url=INTERNAL,
        data_grades=True,
        **kw,
    )


def _confirm(store, grade: str) -> None:
    view = store.project()
    store.confirm_source_grades({s.id: grade for s in view.list_sources()}, by="test")


class Exploding:
    """A store double: any use fails."""

    def __getattr__(self, name):
        raise AssertionError(f"store.{name} used")


# --- helpers --------------------------------------------------------------------------------


def test_project_grade_off_is_empty_and_never_touches_the_store(tmp_path):
    settings = dataclasses.replace(Settings.from_env(), home=tmp_path, external_max_grade="")
    assert project_grade(Exploding(), settings) == ""
    assert model_route.source_grade(Exploding(), settings, object()) == ""


def test_project_grade_values(tmp_path):
    settings = _on(dataclasses.replace(Settings.from_env(), home=tmp_path))
    store = Store.for_home(tmp_path)
    assert project_grade(store, settings) == "O"  # no sources
    a = store.add_source(name="a", kind="files", locator="{}", pg_database="x")
    b = store.add_source(name="b", kind="files", locator="{}", pg_database="y")
    assert project_grade(store, settings) == "R"  # unconfirmed
    store.confirm_source_grades({a.id: "S"}, by="t")
    assert project_grade(store, settings) == "R"  # b has no row
    store.confirm_source_grades({b.id: "C"}, by="t")
    assert project_grade(store, settings) == "C"
    assert project_grade(store.project(), settings) == "C"
    assert model_route.source_grade(store, settings, a) == "S"
    assert model_route.source_grade(store.project(), settings, b) == "C"
    off = dataclasses.replace(settings, data_grades=False)
    assert project_grade(store, off) == "R"  # nothing is confirmed with grades off


def test_embedding_allowed_truth_table(tmp_path):
    base = _on(dataclasses.replace(Settings.from_env(), home=tmp_path))
    ext = dataclasses.replace(
        base, embed_provider="openai", openai_base_url="https://api.x.test/v1"
    )
    assert embedding_allowed("R", dataclasses.replace(ext, external_max_grade=""))  # off
    assert embedding_allowed("R", dataclasses.replace(ext, embed_provider="ollama"))
    assert embedding_allowed("S", ext) and embedding_allowed("O", ext)
    assert not embedding_allowed("C", ext) and not embedding_allowed("R", ext)
    internal = dataclasses.replace(ext, openai_base_url=base.effective_internal_base_url)
    assert embedding_allowed("R", internal)
    same_origin = dataclasses.replace(ext, openai_base_url=INTERNAL.replace("/v1", "/other"))
    assert embedding_allowed("R", same_origin)
    assert not embedding_allowed("R", dataclasses.replace(ext, openai_base_url=""))


# --- llm_for ------------------------------------------------------------------------------


def test_llm_for_header_only_with_routing_on(tmp_path):
    off = dataclasses.replace(Settings.from_env(), home=tmp_path, chat_provider="openai")
    on = _on(off)
    assert GRADE_HEADER not in llm_for(off, grade="C").headers
    assert GRADE_HEADER not in llm_for(on).headers
    assert llm_for(on, grade="C").headers[GRADE_HEADER] == "C"
    double = object()
    assert graded(double, "C") is double
    assert graded(llm_for(on), "").headers.get(GRADE_HEADER) is None


# --- routes: what reaches the router --------------------------------------------------------


@pytest.fixture
def seen(monkeypatch):
    got: list[str | None] = []

    async def structured(self, messages, schema, name):
        got.append(self.headers.get(GRADE_HEADER))
        raise LLMError(502, "stub", "stub")

    monkeypatch.setattr(RouterLLM, "structured", structured)
    return got


@pytest.mark.parametrize("grade", ["C", "S"])
def test_claim_check_and_eval_declare_the_project_grade(svc, seen, grade):  # noqa: F811
    c, token, _ = svc
    api = c.app.state.api
    del api.verify_llm_factory
    api.settings = _on(api.settings, chat_provider="openai")
    _confirm(api.store, grade)
    _tool(c, token, "verify_claim", {"statement": CLAIM, "revision": 1})
    assert seen and set(seen) == {grade}
    seen.clear()
    _set(c)
    run = c.post(f"{API}/eval/runs").json()["run"]
    _wait(c, run["id"])
    assert seen and set(seen) == {grade}


def test_claim_check_without_routing_sends_no_header(svc, seen):  # noqa: F811
    c, token, _ = svc
    api = c.app.state.api
    del api.verify_llm_factory
    api.settings = dataclasses.replace(api.settings, chat_provider="openai")
    _tool(c, token, "verify_claim", {"statement": CLAIM, "revision": 1})
    assert seen and set(seen) == {None}


# --- builds --------------------------------------------------------------------------------


def _record(monkeypatch, *, fail=False):
    inside: list = []

    def compile_(db, settings):
        inside.append(scoped_grade(settings.home))
        if fail:
            raise RuntimeError("boom")
        return {"tables_compiled": 1}

    monkeypatch.setattr(jobs, "upstream_compile", compile_)
    return inside


@pytest.mark.parametrize("fail", [False, True])
def test_build_opens_a_project_grade_scope_and_releases_it(env, monkeypatch, fail):  # noqa: F811
    env["settings"] = _on(env["settings"])
    add_structured(env)
    _confirm(env["store"], "C")
    inside = _record(monkeypatch, fail=fail)
    try:
        run(env)
    except Exception:  # noqa: BLE001 - the failed run may raise or report
        pass
    assert inside == ["C"]
    assert scoped_grade(env["settings"].home) is None


def test_build_off_has_no_scope_and_no_grade_query(env, monkeypatch):  # noqa: F811
    add_structured(env)
    inside = _record(monkeypatch)
    assert run(env).status == "succeeded"
    assert inside == [None]
    assert not (env["settings"].home / "run" / "grade-scope").exists()


def test_build_refuses_external_embeddings_above_the_ceiling(env, monkeypatch):  # noqa: F811
    add_structured(env)
    _confirm(env["store"], "C")
    inside = _record(monkeypatch)
    ext = dataclasses.replace(
        _on(env["settings"]), embed_provider="openai", openai_base_url="https://api.x.test/v1"
    )
    env["settings"] = ext
    with pytest.raises(jobs.JobError, match="embedding_not_allowed"):
        run(env)
    assert inside == []  # before any step
    assert [r for r in env["store"].list_runs(None) if r.kind == "build"] == []
    env["settings"] = dataclasses.replace(ext, embed_provider="ollama")
    assert run(env).status == "succeeded"
    assert inside == ["C"]
