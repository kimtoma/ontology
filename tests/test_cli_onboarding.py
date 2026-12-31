# SPDX-License-Identifier: MIT
"""`init`, `demo` and `provider` through the CLI, with fake detection/setup/engine."""

from pathlib import Path

import pytest
import typer
from typer.testing import CliRunner

from ontology import cli, onboarding
from ontology.cli import app
from ontology.engine import pg
from ontology.onboarding import Detection, ProviderInfo
from ontology.store.db import Store

runner = CliRunner()
#: The real init step 6 (the ``fakes`` fixture replaces it).
REAL_INIT_SETUP = cli._init_setup


def _det(env_path, *, claude=False, codex=False, ollama=True, node=True) -> Detection:
    infos = {
        "ollama": ProviderInfo("ollama", ollama, ollama, "local", ""),
        "openai": ProviderInfo("openai", False, False, "base URL not set", "set it"),
        "claude": ProviderInfo(
            "claude", True, claude, "logged in" if claude else "not logged in", "claude auth login"
        ),
        "codex": ProviderInfo("codex", codex, codex, "-", "codex login"),
    }
    return Detection(
        postgres_ok=True,
        postgres_detail="ok",
        docker=True,
        providers=infos,
        ollama_models=ollama,
        node_ok=node,
        node_detail="v22" if node else "node not found",
        kordoc=False,
        ocr_ready=False,
        env_exists=Path(env_path).is_file(),
        env_path=Path(env_path),
    )


def fake_init_tail(monkeypatch, calls: dict, state: dict | None = None) -> None:
    """Steps 7-8 of init and every docker call, faked (never starts services, containers
    or a build). *state*: ``docker`` status, ``listening`` ports, ``built``, ``checks``."""
    from ontology import containers
    from ontology.doctor import Check

    state = state if state is not None else {}
    state.setdefault("docker", "missing")
    state.setdefault("listening", set())
    state.setdefault("built", False)
    calls.setdefault("compose", [])
    calls.setdefault("services", 0)
    calls.setdefault("demo", [])

    def services():
        calls["services"] += 1
        return state.get("checks") or [
            Check("postgres", "OK", "ontology@localhost:5432"),
            Check("ollama", "OK", "has bge-m3"),
            Check("chat route", "OK", "service up"),
        ]

    def compose_up(services, *, profiles=(), env=None, **kw):
        calls["compose"].append((list(services), list(profiles), dict(env or {})))
        if state.get("compose_fails"):
            raise containers.ContainerError("`docker compose up db` failed: boom")
        for hook in state.get("on_compose", []):
            hook(list(services), dict(env or {}))

    monkeypatch.setattr(cli, "_init_services", services)
    monkeypatch.setattr(cli, "_init_demo", lambda replace: calls["demo"].append(replace))
    monkeypatch.setattr(cli, "_init_sample_built", lambda: state["built"])
    monkeypatch.setattr(cli, "_sleep", lambda s: None)
    monkeypatch.setattr(containers, "docker_status", lambda **kw: state["docker"])
    monkeypatch.setattr(containers, "compose_available", lambda **kw: True)
    monkeypatch.setattr(
        containers, "port_listening", lambda port, *a, **k: port in state["listening"]
    )
    monkeypatch.setattr(containers, "compose_up", compose_up)
    monkeypatch.setattr(containers, "system", lambda: state.get("os", "Linux"))


@pytest.fixture
def fakes(isolated_env, monkeypatch):
    calls: dict = {"setup": [], "pg": 0}
    state = {"det": {}, "pg_ok": True}

    def setup_database(settings):
        calls["pg"] += 1
        calls.setdefault("pg_ports", []).append(settings.postgres_port)
        ok = state["pg_ok"]
        if callable(ok):
            ok = ok(settings)
        if not ok:
            raise pg.SetupError(
                f"cannot prepare database ontology on localhost:{settings.postgres_port}"
            )
        return "database ontology exists; extensions vector, pg_trgm"

    monkeypatch.setattr(pg, "setup_database", setup_database)
    monkeypatch.setattr(
        onboarding,
        "detect_environment",
        lambda settings, env_path=None: _det(env_path, **state["det"]),
    )
    monkeypatch.setattr(cli, "_init_setup", lambda docs: calls["setup"].append(docs))
    fake_init_tail(monkeypatch, calls, state)
    env = Path(isolated_env) / "conf" / ".env"
    return calls, state, env


def test_init_yes_happy_path_writes_env_from_the_template(fakes):
    calls, state, env = fakes
    state["det"] = {"claude": True}
    res = runner.invoke(app, ["init", "--yes", "--env", str(env)])
    assert res.exit_code == 0, res.output
    text = env.read_text(encoding="utf-8")
    assert "ONTOLOGY_CHAT_PROVIDER=claude\n" in text
    assert "ONTOLOGY_CLAUDE_MODEL=claude-sonnet-5-5\n" in text
    assert "ONTOLOGY_EMBED_PROVIDER=ollama\n" in text
    assert "# --- Postgres 17 + pgvector" in text  # the template's comments are kept
    for n in range(1, 10):
        assert f"[{n}/9]" in res.output
    assert calls["setup"] == [True]  # node >= 20 -> documents by default
    assert calls["services"] == 1 and calls["demo"] == [True]  # --yes builds the sample
    assert calls["compose"] == []  # Postgres and Ollama answered: nothing started
    assert "created" in res.output and "next: uv run onto ui" in res.output
    assert "LOGGED IN" in res.output


def test_init_yes_defaults_to_ollama_and_no_docs_without_node(fakes):
    calls, state, env = fakes
    state["det"] = {"node": False}
    res = runner.invoke(app, ["init", "--yes", "--env", str(env)])
    assert res.exit_code == 0, res.output
    assert "ONTOLOGY_CHAT_PROVIDER=ollama" in env.read_text(encoding="utf-8")
    assert calls["setup"] == [False] and "install Node.js 20+" in res.output
    assert res.output.rstrip().endswith("next: uv run onto ui")


def test_init_postgres_down_with_yes_exits_2_with_the_remedy(fakes):
    calls, state, env = fakes
    state["pg_ok"] = False  # and no docker (the fixture's default)
    res = runner.invoke(app, ["init", "--yes", "--env", str(env)])
    assert res.exit_code == 2
    assert "Docker is not installed" in res.output and "install Docker" in res.output
    assert "POSTGRES_HOST" in res.output
    assert calls["setup"] == [] and calls["pg"] == 1 and not env.exists()
    assert calls["compose"] == []


def test_init_postgres_retry_interactively(fakes):
    calls, state, env = fakes
    state["pg_ok"] = False
    res = runner.invoke(app, ["init", "--env", str(env)], input="y\ny\ny\n")
    assert res.exit_code == 2 and calls["pg"] == 4  # first try + 3 retries
    assert res.output.count("press Enter to retry, or n to stop [Y/n]") == 3
    assert "Postgres is not reachable at localhost:5432" in res.output


def test_init_claude_not_logged_in_retries_after_login(fakes, monkeypatch):
    calls, state, env = fakes
    answers = iter([False, True])

    def info(settings, name):
        ok = next(answers)
        return ProviderInfo(name, True, ok, "logged in (claude.ai)" if ok else "not logged in")

    monkeypatch.setattr(onboarding, "provider_info", info)
    # retry (not yet) -> retry (ok) -> chat model default -> no documents
    res = runner.invoke(
        app, ["init", "--provider", "claude", "--env", str(env)], input="y\ny\n\nn\n"
    )
    assert res.exit_code == 0, res.output
    assert "claude auth login" in res.output and "still not ready" in res.output
    assert "ONTOLOGY_CHAT_PROVIDER=claude" in env.read_text(encoding="utf-8")
    assert calls["setup"] == [False]


def test_init_claude_not_logged_in_with_yes_exits_2(fakes):
    calls, _state, env = fakes
    res = runner.invoke(app, ["init", "--yes", "--provider", "claude", "--env", str(env)])
    assert res.exit_code == 2 and "claude auth login" in res.output and calls["setup"] == []


def test_init_openai_never_asks_for_the_key(fakes):
    calls, _state, env = fakes
    res = runner.invoke(
        app,
        ["init", "--provider", "openai", "--env", str(env)],
        input="https://api.example.com/v1/\nmodel-x\n\nn\n",
    )
    assert res.exit_code == 0, res.output
    text = env.read_text(encoding="utf-8")
    assert "ONTOLOGY_OPENAI_BASE_URL=https://api.example.com/v1\n" in text
    assert "ONTOLOGY_OPENAI_CHAT_MODEL=model-x\n" in text
    assert "ONTOLOGY_EMBED_PROVIDER=ollama\n" in text
    assert "\nONTOLOGY_OPENAI_API_KEY=" not in text  # still the commented template line
    prompts = [line for line in res.output.splitlines() if line.rstrip().endswith(":")]
    assert not any("key" in p.lower() for p in prompts)
    assert "Add ONTOLOGY_OPENAI_API_KEY=… to .env yourself" in res.output


def test_init_merges_an_existing_env_with_a_backup(fakes):
    _calls, state, env = fakes
    env.parent.mkdir(parents=True)
    original = (
        "# my settings\nONTOLOGY_PORT=7810\nONTOLOGY_CHAT_PROVIDER=ollama  \nPOSTGRES_USER=me\n"
    )
    env.write_text(original, encoding="utf-8")
    state["det"] = {"codex": True}
    res = runner.invoke(app, ["init", "--yes", "--no-docs", "--env", str(env)])
    assert res.exit_code == 0, res.output
    text = env.read_text(encoding="utf-8")
    # the provider the file already selects is kept; the recommendation is only a hint
    assert text.startswith(
        "# my settings\nONTOLOGY_PORT=7810\nONTOLOGY_CHAT_PROVIDER=ollama  \nPOSTGRES_USER=me\n"
    )
    assert "# --- Set by onto init ---\n" in text
    assert "ONTOLOGY_OLLAMA_CHAT_MODEL=" in text and "ONTOLOGY_CODEX_MODEL" not in text
    backups = list(env.parent.glob(".env.bak-*"))
    assert len(backups) == 1 and backups[0].read_text(encoding="utf-8") == original
    assert "ONTOLOGY_CHAT_PROVIDER:" not in res.output
    assert "keeping the current provider ollama" in res.output
    assert "recommended: codex" in res.output
    # running it again changes nothing and makes no new backup
    again = runner.invoke(app, ["init", "--yes", "--no-docs", "--env", str(env)])
    assert again.exit_code == 0 and "no changes" in again.output
    assert len(list(env.parent.glob(".env.bak-*"))) == 1


def test_init_keeps_claude_chat_with_openai_embeddings(fakes):
    calls, state, env = fakes
    env.parent.mkdir(parents=True)
    original = (
        "ONTOLOGY_CHAT_PROVIDER=claude\nONTOLOGY_EMBED_PROVIDER=openai\n"
        "ONTOLOGY_OPENAI_BASE_URL=https://api.example.com/v1\n"
        "ONTOLOGY_OPENAI_EMBED_MODEL=text-embed-x\n"
    )
    env.write_text(original, encoding="utf-8")
    state["det"] = {"claude": True, "codex": True}
    res = runner.invoke(app, ["init", "--yes", "--no-docs", "--env", str(env)])
    assert res.exit_code == 0, res.output
    text = env.read_text(encoding="utf-8")
    assert text.startswith(original)
    assert "ONTOLOGY_EMBED_PROVIDER=ollama" not in text
    assert "embeddings: openai text-embed-x (current, kept)" in res.output


def test_init_interactive_default_is_the_current_provider(fakes):
    calls, state, env = fakes
    env.parent.mkdir(parents=True)
    env.write_text("ONTOLOGY_CHAT_PROVIDER=ollama\n", encoding="utf-8")
    state["det"] = {"claude": True}
    # Enter at the provider prompt -> the current one; model default; no docs
    res = runner.invoke(app, ["init", "--env", str(env)], input="\n\nn\n")
    assert res.exit_code == 0, res.output
    assert "Chat provider (current: ollama; recommended: claude)" in res.output
    assert "[ollama]" in res.output
    assert "ONTOLOGY_CHAT_PROVIDER=ollama\n" in env.read_text(encoding="utf-8")
    # choosing the recommended (non-default) provider switches it
    res = runner.invoke(app, ["init", "--env", str(env)], input="claude\n\nn\n")
    assert res.exit_code == 0, res.output
    assert "ONTOLOGY_CHAT_PROVIDER=claude\n" in env.read_text(encoding="utf-8")


def test_init_does_not_mistake_the_old_env_value_for_a_shell_override(fakes, monkeypatch):
    """The value this process loaded from .env (now rewritten) is not a shell variable."""
    from ontology import config

    _calls, state, env = fakes
    env.parent.mkdir(parents=True)
    env.write_text("ONTOLOGY_CHAT_PROVIDER=ollama\n", encoding="utf-8")
    monkeypatch.setenv("ONTOLOGY_ENV_FILE", str(env))
    monkeypatch.setenv("ONTOLOGY_CHAT_PROVIDER", "ollama")  # as load_env copied it
    monkeypatch.setitem(config._DOTENV_LOADED, "ONTOLOGY_CHAT_PROVIDER", "ollama")
    state["det"] = {"claude": True}
    res = runner.invoke(app, ["init", "--env", str(env)], input="claude\n\nn\n")
    assert res.exit_code == 0, res.output
    assert "ONTOLOGY_CHAT_PROVIDER=claude\n" in env.read_text(encoding="utf-8")
    assert "ONTOLOGY_CHAT_PROVIDER: ollama -> claude" in res.output
    assert "your shell sets" not in res.output


def test_init_without_env_selection_takes_the_recommendation(fakes):
    _calls, state, env = fakes
    state["det"] = {"codex": True}
    res = runner.invoke(app, ["init", "--yes", "--no-docs", "--env", str(env)])
    assert res.exit_code == 0, res.output
    text = env.read_text(encoding="utf-8")
    assert "ONTOLOGY_CHAT_PROVIDER=codex\n" in text
    assert "ONTOLOGY_EMBED_PROVIDER=ollama\n" in text


def test_init_setup_prints_no_competing_next_line(fakes, monkeypatch):
    """The real setup body inside init: no `next: up` line, and the kordoc skip names
    what to do in init terms."""
    from ontology.engine import migrate

    calls, _state, env = fakes
    monkeypatch.setattr(cli, "_init_setup", REAL_INIT_SETUP)
    monkeypatch.setattr(migrate, "run_migrations", lambda s: None)
    monkeypatch.setattr(migrate, "current_revision", lambda s: "abc")
    monkeypatch.setattr(migrate, "head_revision", lambda: "abc")
    monkeypatch.setattr(cli, "setup", _setup_skipping_models(cli.setup))
    res = runner.invoke(app, ["init", "--yes", "--no-docs", "--env", str(env)])
    assert res.exit_code == 0, res.output
    assert "next: uv run onto up" not in res.output
    assert "answer yes to document support or run" in res.output
    assert "uv run onto tools install-kordoc` later" in res.output
    assert res.output.count("next:") == 1


def _setup_skipping_models(real):
    def setup(**kw):
        return real(**{**kw, "skip_models": True})

    return setup


# --- demo -----------------------------------------------------------------------------


@pytest.fixture
def demo_env(isolated_env, monkeypatch):
    root = Path(isolated_env) / "samples"
    (root / "quickstart" / "structured").mkdir(parents=True)
    (root / "quickstart" / "structured" / "a.csv").write_text("id\n1\n", encoding="utf-8")
    (root / "quickstart" / "documents").mkdir()
    (root / "quickstart" / "documents" / "b.md").write_text("# B\n본문\n", encoding="utf-8")
    monkeypatch.setenv("ONTOLOGY_SAMPLES_DIR", str(root))
    calls: list = []
    monkeypatch.setattr(cli, "up", lambda: calls.append("up"))
    monkeypatch.setattr(
        cli,
        "build",
        lambda source, resume, no_cache: (
            calls.append(("build", tuple(source), resume))
            if no_cache is False
            else pytest.fail("demo must call build with no_cache=False")
        ),
    )
    monkeypatch.setattr(cli, "export", lambda **kw: calls.append("export"))
    monkeypatch.setattr(cli, "ui", lambda no_browser: calls.append(("ui", no_browser)))
    from ontology.structured import remove

    monkeypatch.setattr(remove, "backend_is_ours", lambda settings: False)
    return calls


def _move_quick(isolated_env):
    from ontology.config import Settings

    store = Store.for_home(Settings.from_env().home)
    store.set_locator(store.get_source("quick").id, '{"path": "/old/place", "recursive": false}')
    return store


def test_demo_asks_before_replacing_a_source(demo_env, isolated_env, monkeypatch):
    from ontology.structured import remove

    removed = []

    def fake_remove(settings, store, src, **kw):
        removed.append(src.name)
        store.delete_source(src.id)

    monkeypatch.setattr(remove, "remove_source", fake_remove)
    assert runner.invoke(app, ["demo", "--no-open"]).exit_code == 0
    store = _move_quick(isolated_env)
    # no stdin (scripts) and no --replace: stop with the hint, nothing deleted
    res = runner.invoke(app, ["demo", "--no-open"])
    assert res.exit_code == 2, res.output
    assert "Replace source quick (its database and extracted concepts will be deleted)?" in (
        res.output
    )
    assert "[y/N]" in res.output and "--replace" in res.output and removed == []
    # an explicit "n" keeps it too
    res = runner.invoke(app, ["demo", "--no-open"], input="n\n")
    assert res.exit_code == 2 and removed == []
    assert store.get_source("quick").locator.startswith('{"path": "/old/place"')
    # "y" replaces
    res = runner.invoke(app, ["demo", "--no-open"], input="y\n")
    assert res.exit_code == 0, res.output
    assert removed == ["quick"]
    # each registration is audited like POST /samples/load
    from ontology.store.accounts import Accounts

    loads = [e for e in Accounts(store).list_audit() if e["action"] == "samples.load"]
    assert [(e["target"], e["actor"], e["detail"].get("via")) for e in loads] == [
        ("quickstart", "cli", "cli")
    ] * 2
    assert {e["project_id"] for e in loads} == {store.project().id}


def test_demo_replace_flag_skips_the_question(demo_env, isolated_env, monkeypatch):
    from ontology.structured import remove

    removed = []

    def fake_remove(settings, store, src, **kw):
        removed.append(src.name)
        store.delete_source(src.id)

    monkeypatch.setattr(remove, "remove_source", fake_remove)
    assert runner.invoke(app, ["demo", "--no-open"]).exit_code == 0
    _move_quick(isolated_env)
    res = runner.invoke(app, ["demo", "--no-open", "--replace"])
    assert res.exit_code == 0, res.output
    assert removed == ["quick"] and "Replace source" not in res.output
    assert "extracted concepts are deleted" in res.output


def test_demo_prunes_orphaned_connections_after_up(demo_env, monkeypatch):
    from ontology.engine import client as client_mod
    from ontology.structured import remove

    fake = FakeBackend(["ontology_src_gone", "ontology_src_quick", "userdb"])
    monkeypatch.setattr(client_mod, "BackendClient", lambda *a, **k: fake)
    monkeypatch.setattr(remove, "backend_is_ours", lambda settings: True)
    monkeypatch.setattr(pg, "database_exists", lambda settings, name: name != "ontology_src_gone")
    res = runner.invoke(app, ["demo", "--no-open"])
    assert res.exit_code == 0, res.output
    # only the connection whose database is gone; a live unowned one (another checkout,
    # a reset data/) is reported and kept
    assert fake.deleted == ["ontology_src_gone"]
    assert "ontology_src_quick" in fake.names
    assert "pruning upstream connections whose database is gone" in res.output
    assert "no source in this checkout (kept" in res.output
    assert demo_env[0] == "up"


def test_demo_survives_a_postgres_error_in_the_orphan_check(demo_env, monkeypatch):
    import psycopg

    from ontology.engine import client as client_mod
    from ontology.structured import remove

    fake = FakeBackend(["ontology_src_gone"])
    monkeypatch.setattr(client_mod, "BackendClient", lambda *a, **k: fake)
    monkeypatch.setattr(remove, "backend_is_ours", lambda settings: True)

    def down(settings, name):
        raise psycopg.OperationalError("connection refused\nmore")

    monkeypatch.setattr(pg, "database_exists", down)
    res = runner.invoke(app, ["demo", "--no-open"])
    assert res.exit_code == 0, res.output
    assert res.exception is None and fake.deleted == []
    assert "Postgres is not reachable (connection refused)" in res.output
    assert "docker compose up -d" in res.output


class FakeBackend:
    def __init__(self, names, down=False):
        self.names = list(names)
        self.deleted: list[str] = []
        self.down = down

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def list_connections(self):
        from ontology.engine.client import BackendUnavailable

        if self.down:
            raise BackendUnavailable("upstream backend not reachable")
        return [{"database_name": n} for n in self.names]

    def delete_connection(self, name):
        self.names.remove(name)
        self.deleted.append(name)
        return {}

    def database_id_by_name(self, name):
        return None


def test_tools_prune_connections(isolated_env, monkeypatch):
    from ontology.config import Settings
    from ontology.engine import client as client_mod

    store = Store.for_home(Settings.from_env().home)
    store.add_source(name="keep", kind="files", locator="{}", pg_database="ontology_src_keep")
    names = ["ontology_src_keep", "ontology_src_old", "Autoontology_src_x", "crm"]
    fake = FakeBackend(names)
    monkeypatch.setattr(client_mod, "BackendClient", lambda *a, **k: fake)
    monkeypatch.setattr(pg, "database_exists", lambda settings, name: True)
    dry = runner.invoke(app, ["tools", "prune-connections", "--dry-run", "--include-unowned"])
    assert dry.exit_code == 0, dry.output
    assert "orphan: ontology_src_old (no registered source)" in dry.output
    assert "keep" not in dry.output and "crm" not in dry.output and fake.deleted == []
    # live but unowned: only reported without --include-unowned
    res = runner.invoke(app, ["tools", "prune-connections"])
    assert res.exit_code == 0, res.output
    assert fake.deleted == [] and "unowned: ontology_src_old" in res.output
    assert "--include-unowned" in res.output
    bad = runner.invoke(app, ["tools", "prune-connections", "--drop-db"])
    assert bad.exit_code == 2 and fake.deleted == []
    res = runner.invoke(app, ["tools", "prune-connections", "--include-unowned"])
    assert res.exit_code == 0, res.output
    assert fake.deleted == ["ontology_src_old"]
    assert "deleted upstream connection ontology_src_old" in res.output
    assert "no orphaned" in runner.invoke(app, ["tools", "prune-connections"]).output
    fake.down = True
    down = runner.invoke(app, ["tools", "prune-connections"])
    assert down.exit_code == 1 and "onto up" in down.output


def test_tools_prune_connections_deletes_dead_ones_by_default(isolated_env, monkeypatch):
    from ontology.engine import client as client_mod

    fake = FakeBackend(["ontology_src_dead", "ontology_src_live", "ontology_src_b"])
    monkeypatch.setattr(client_mod, "BackendClient", lambda *a, **k: fake)
    monkeypatch.setattr(pg, "database_exists", lambda settings, name: name != "ontology_src_dead")
    res = runner.invoke(app, ["tools", "prune-connections"])
    assert res.exit_code == 0, res.output
    assert fake.deleted == ["ontology_src_dead"]
    # names limit an --include-unowned run
    res = runner.invoke(
        app, ["tools", "prune-connections", "ontology_src_live", "--include-unowned"]
    )
    assert res.exit_code == 0, res.output
    assert fake.deleted == ["ontology_src_dead", "ontology_src_live"]
    assert fake.names == ["ontology_src_b"]


def test_demo_runs_the_steps_in_order(demo_env):
    res = runner.invoke(app, ["demo", "--no-open"])
    assert res.exit_code == 0, res.output
    assert demo_env == [
        "up",
        ("build", ("quick", "quick-docs"), False),
        "export",
        ("ui", True),
    ]
    assert "quick: created" in res.output and "≈ estimate" in res.output
    assert "What to look at next: Ontology → Graph → Playground" in res.output
    from ontology.config import Settings

    store = Store.for_home(Settings.from_env().home)
    assert [s.name for s in store.list_sources()] == ["quick", "quick-docs"]
    demo_env.clear()
    again = runner.invoke(app, ["demo", "--resume"])
    assert again.exit_code == 0, again.output
    assert "already registered" in again.output
    assert demo_env[1] == ("build", ("quick", "quick-docs"), True) and demo_env[-1] == ("ui", False)
    assert len(store.list_sources()) == 2


def test_demo_build_failure_propagates_and_skips_export(demo_env, monkeypatch):
    def fail(source, resume, no_cache):
        demo_env.append("build")
        raise typer.Exit(code=1)

    monkeypatch.setattr(cli, "build", fail)
    res = runner.invoke(app, ["demo", "--no-open"])
    assert res.exit_code == 1 and demo_env == ["up", "build"]
    assert "demo --resume" in res.output


def test_demo_unknown_or_missing_set_exits_2(demo_env):
    res = runner.invoke(app, ["demo", "--set", "nope"])
    assert res.exit_code == 2 and "unknown sample set" in res.output
    res = runner.invoke(app, ["demo", "--set", "hanbit"])
    assert res.exit_code == 2 and "git pull" in res.output and demo_env == []


# --- provider ---------------------------------------------------------------------------


def test_provider_status_table(isolated_env, monkeypatch):
    from ontology.web.providers import probe

    monkeypatch.setattr(
        onboarding,
        "provider_info",
        lambda s, n: ProviderInfo(
            n, n != "codex", n == "ollama", "", "" if n == "ollama" else f"fix {n}"
        ),
    )
    monkeypatch.setattr(
        probe,
        "last_test",
        lambda s, n: (
            {"ok": True, "seconds": 2.9, "at": "2026-10-29T01:02:03+00:00"}
            if n == "claude"
            else None
        ),
    )
    res = runner.invoke(app, ["provider", "status"])
    assert res.exit_code == 0, res.output
    assert "* ollama" in res.output and "openai/qwen3:8b" in res.output
    assert "ok 2.9s (2026-10-29T01:02)" in res.output and "fix codex" in res.output
    assert "claude-sonnet-5-5" in res.output


def test_provider_test_ok_and_failure(isolated_env, monkeypatch):
    from ontology.web.providers import probe

    results = iter(
        [
            {"ok": True, "model": "m", "answer": "pong", "seconds": 1.0, "via": "in-process"},
            {"ok": False, "error": "not logged in", "remedy": "claude auth login", "seconds": 0.2},
        ]
    )
    monkeypatch.setattr(probe, "run_test", lambda settings, provider=None: next(results))
    ok = runner.invoke(app, ["provider", "test"])
    assert ok.exit_code == 0 and "answered 'pong'" in ok.output
    bad = runner.invoke(app, ["provider", "test", "--provider", "claude"])
    assert bad.exit_code == 1 and "fix: claude auth login" in bad.output


def test_provider_use_edits_env_in_place(isolated_env, monkeypatch):
    env = Path(isolated_env) / ".env"
    env.write_text("# keep me\nONTOLOGY_CHAT_PROVIDER=claude\n# ONTOLOGY_CODEX_MODEL=x\n")
    monkeypatch.setenv("ONTOLOGY_ENV_FILE", str(env))
    monkeypatch.setattr(
        onboarding,
        "provider_info",
        lambda s, n: ProviderInfo(n, True, False, "logged out", "codex login"),
    )
    res = runner.invoke(app, ["provider", "use", "codex", "--chat-model", "gpt-5.5"])
    assert res.exit_code == 0, res.output
    assert env.read_text() == (
        "# keep me\nONTOLOGY_CHAT_PROVIDER=codex\nONTOLOGY_CODEX_MODEL=gpt-5.5\n"
    )
    assert "restart: uv run onto down && uv run onto up" in res.output
    assert "codex login" in res.output
    assert len(list(Path(isolated_env).glob(".env.bak-*"))) == 1
    assert runner.invoke(app, ["provider", "use", "nope"]).exit_code == 2


def test_provider_use_warns_about_a_shell_override(isolated_env, monkeypatch):
    env = Path(isolated_env) / ".env"
    env.write_text("ONTOLOGY_CHAT_PROVIDER=claude\n")
    monkeypatch.setenv("ONTOLOGY_ENV_FILE", str(env))
    monkeypatch.setenv("ONTOLOGY_CHAT_PROVIDER", "ollama")
    monkeypatch.setattr(onboarding, "provider_info", lambda s, n: ProviderInfo(n, True, True))
    res = runner.invoke(app, ["provider", "use", "codex"])
    assert res.exit_code == 0, res.output
    assert "your shell sets ONTOLOGY_CHAT_PROVIDER=ollama" in res.output
    assert "unset ONTOLOGY_CHAT_PROVIDER" in res.output


def test_provider_use_does_not_mistake_the_old_env_value_for_a_shell_override(
    isolated_env, monkeypatch
):
    """The value this process loaded from .env (now rewritten) is not a shell variable."""
    from ontology import config

    env = Path(isolated_env) / ".env"
    env.write_text("ONTOLOGY_CHAT_PROVIDER=ollama\n")
    monkeypatch.setenv("ONTOLOGY_ENV_FILE", str(env))
    monkeypatch.setenv("ONTOLOGY_CHAT_PROVIDER", "ollama")  # as load_env copied it
    monkeypatch.setitem(config._DOTENV_LOADED, "ONTOLOGY_CHAT_PROVIDER", "ollama")
    monkeypatch.setattr(onboarding, "provider_info", lambda s, n: ProviderInfo(n, True, True))
    res = runner.invoke(app, ["provider", "use", "codex"])
    assert res.exit_code == 0, res.output
    assert "ONTOLOGY_CHAT_PROVIDER: ollama -> codex" in res.output
    assert "your shell sets" not in res.output


def test_setup_names_the_vision_model_even_when_models_are_skipped(isolated_env, monkeypatch):
    from ontology.engine import migrate

    monkeypatch.setenv("ONTOLOGY_VISION_MODEL", "gemma4:e4b")
    monkeypatch.setattr(pg, "setup_database", lambda s: "database ok")
    monkeypatch.setattr(migrate, "run_migrations", lambda s: None)
    monkeypatch.setattr(migrate, "current_revision", lambda s: "abc")
    monkeypatch.setattr(migrate, "head_revision", lambda: "abc")
    res = runner.invoke(app, ["setup", "--skip-models"])
    assert res.exit_code == 0, res.output
    assert "vision model: gemma4:e4b skipped (--skip-models)" in res.output


def test_provider_use_sets_embeddings_and_the_openai_endpoint(isolated_env, monkeypatch):
    env = Path(isolated_env) / ".env"
    env.write_text("ONTOLOGY_CHAT_PROVIDER=claude\n")
    monkeypatch.setenv("ONTOLOGY_ENV_FILE", str(env))
    res = runner.invoke(
        app,
        [
            "provider",
            "use",
            "openai",
            "--openai-chat-model",
            "gpt-test",
            "--base-url",
            "https://api.test/v1/",
            "--embed",
            "openai",
            "--embed-model",
            "text-embedding-test",
        ],
    )
    assert res.exit_code == 0, res.output
    text = env.read_text()
    assert "ONTOLOGY_CHAT_PROVIDER=openai" in text
    assert "ONTOLOGY_OPENAI_CHAT_MODEL=gpt-test" in text
    assert "ONTOLOGY_OPENAI_BASE_URL=https://api.test/v1\n" in text
    assert "ONTOLOGY_EMBED_PROVIDER=openai" in text
    assert "ONTOLOGY_OPENAI_EMBED_MODEL=text-embedding-test" in text
    assert "API key is never taken on the command line" in res.output
    assert "/ui/settings" in res.output and "uv run onto restart" in res.output
    for bad in (["--embed", "gemini"], ["--base-url", "ftp://x"], ["--embed-model", "a b"]):
        assert runner.invoke(app, ["provider", "use", "claude", *bad]).exit_code == 2, bad


KEY = "ONTOLOGY_OPENAI_API_KEY"


def _openai_env(isolated_env, monkeypatch, *, key_in_file: bool) -> Path:
    env = Path(isolated_env) / ".env"
    lines = [
        "ONTOLOGY_CHAT_PROVIDER=openai",
        "ONTOLOGY_OPENAI_BASE_URL=https://first.example/v1",
    ]
    if key_in_file:
        lines.append(f"{KEY}=sk-first-synthetic")
    env.write_text("\n".join(lines) + "\n")
    monkeypatch.setenv("ONTOLOGY_ENV_FILE", str(env))
    monkeypatch.delenv(KEY, raising=False)
    monkeypatch.delenv("ONTOLOGY_OPENAI_BASE_URL", raising=False)
    return env


@pytest.mark.parametrize("where", ["file", "shell"])
def test_provider_use_refuses_another_origin_while_a_key_is_saved(isolated_env, monkeypatch, where):
    """The saved key belongs to its endpoint: a new origin is refused, nothing is written."""
    env = _openai_env(isolated_env, monkeypatch, key_in_file=where == "file")
    if where == "shell":  # not the value an earlier test's .env load recorded
        monkeypatch.setenv(KEY, "sk-first-shell-synthetic")
    before = env.read_text()
    res = runner.invoke(
        app, ["provider", "use", "openai", "--base-url", "https://second.example/v1"]
    )
    assert res.exit_code == 2, res.output
    assert "https://first.example:443" in res.output and "/ui/settings" in res.output
    assert "sk-first" not in res.output
    assert env.read_text() == before
    assert not list(Path(isolated_env).glob(".env.bak-*"))


def test_provider_use_keeps_the_key_on_the_same_origin(isolated_env, monkeypatch):
    env = _openai_env(isolated_env, monkeypatch, key_in_file=True)
    for url in ("https://first.example/v1/", "https://First.Example:443/v2"):
        res = runner.invoke(app, ["provider", "use", "openai", "--base-url", url])
        assert res.exit_code == 0, res.output
        assert f"{KEY}=sk-first-synthetic" in env.read_text()


def test_provider_use_clear_api_key_drops_the_file_key(isolated_env, monkeypatch):
    env = _openai_env(isolated_env, monkeypatch, key_in_file=True)
    res = runner.invoke(
        app,
        ["provider", "use", "openai", "--base-url", "https://second.example/v1", "--clear-api-key"],
    )
    assert res.exit_code == 0, res.output
    text = env.read_text()
    assert KEY not in text and "ONTOLOGY_OPENAI_BASE_URL=https://second.example/v1" in text
    assert "sk-first" not in res.output


def test_provider_use_clear_api_key_cannot_drop_a_shell_key(isolated_env, monkeypatch):
    env = _openai_env(isolated_env, monkeypatch, key_in_file=False)
    monkeypatch.setenv(KEY, "sk-first-shell-synthetic")
    before = env.read_text()
    res = runner.invoke(
        app,
        ["provider", "use", "openai", "--base-url", "https://second.example/v1", "--clear-api-key"],
    )
    assert res.exit_code == 2, res.output
    assert f"unset {KEY}" in res.output and "sk-first" not in res.output
    assert env.read_text() == before


def test_restart_runs_the_helper_in_the_foreground(isolated_env, monkeypatch):
    import subprocess

    calls = []

    def call(argv, env):
        calls.append((argv, env))
        return 0

    monkeypatch.setattr(subprocess, "call", call)
    monkeypatch.setenv("ONTOLOGY_DERIVED_ENV", "REASONING_MODEL")
    monkeypatch.setenv("REASONING_MODEL", "openai/derived")
    res = runner.invoke(app, ["restart"])
    assert res.exit_code == 0, res.output
    argv, env = calls[0]
    assert argv[1:3] == ["-m", "ontology.engine.restart"] and "--home" in argv
    assert "--only" not in argv and "REASONING_MODEL" not in env
    runner.invoke(app, ["restart", "--only", "backend"])
    assert calls[1][0][-2:] == ["--only", "backend"]
    assert runner.invoke(app, ["restart", "--only", "service"]).exit_code == 2
    monkeypatch.setattr(subprocess, "call", lambda argv, env: 1)
    res = runner.invoke(app, ["restart"])
    assert res.exit_code == 1 and "restart failed" in res.output


def test_provider_use_leaves_a_private_env(isolated_env, monkeypatch):
    import stat

    env = Path(isolated_env) / ".env"
    env.write_text("ONTOLOGY_CHAT_PROVIDER=claude\nONTOLOGY_OPENAI_API_KEY=sk-x1234567\n")
    env.chmod(0o644)
    monkeypatch.setenv("ONTOLOGY_ENV_FILE", str(env))
    monkeypatch.setattr(onboarding, "provider_info", lambda s, n: ProviderInfo(n, True, True))
    assert runner.invoke(app, ["provider", "use", "codex"]).exit_code == 0
    assert stat.S_IMODE(env.stat().st_mode) == 0o600
    (backup,) = Path(isolated_env).glob(".env.bak-*")
    assert stat.S_IMODE(backup.stat().st_mode) == 0o600 and "sk-x1234567" not in backup.read_text()


# --- init starts what is missing: bundled Postgres / Ollama, services, the sample -------


def _start_on_compose(state):
    started: dict = {}

    def hook(services, env):
        for s in services:
            started[s] = env

    state["on_compose"] = [hook]
    return started


def test_init_starts_the_bundled_postgres_when_nothing_listens(fakes):
    calls, state, env = fakes
    state["docker"] = "ready"
    started = _start_on_compose(state)
    state["pg_ok"] = lambda settings: "db" in started
    state["det"] = {"claude": True}
    res = runner.invoke(app, ["init", "--yes", "--env", str(env)])
    assert res.exit_code == 0, res.output
    assert [c[0] for c in calls["compose"]] == [["db"]]
    assert started["db"]["POSTGRES_PORT"] == "5432"
    assert "starting the bundled Postgres" in res.output
    text = env.read_text(encoding="utf-8")
    assert "ONTOLOGY_COMPOSE_SERVICES=db\n" in text
    assert "\nPOSTGRES_PORT=5432\n" in text  # unchanged (the template's value)
    # running init again: Postgres answers, nothing is started twice
    calls["compose"].clear()
    again = runner.invoke(app, ["init", "--yes", "--env", str(env)])
    assert again.exit_code == 0, again.output
    assert calls["compose"] == [] and "ONTOLOGY_COMPOSE_SERVICES=db\n" in env.read_text()


def test_init_asks_before_starting_the_bundled_postgres(fakes):
    calls, state, env = fakes
    state["docker"] = "ready"
    state["pg_ok"] = False
    # no -> the manual fixes, retry -> no
    res = runner.invoke(app, ["init", "--env", str(env)], input="n\nn\n")
    assert res.exit_code == 2
    assert "Start the bundled Postgres 17 + pgvector in Docker on port 5432? [Y/n]" in res.output
    assert calls["compose"] == [] and "docker compose up -d" in res.output


def test_init_leaves_another_postgres_alone_and_uses_a_free_port(fakes):
    calls, state, env = fakes
    state["docker"] = "ready"
    state["listening"] = {5432, 55432}  # someone's Postgres, and something on 55432
    started = _start_on_compose(state)
    # the other server refuses our login; ours answers once started
    state["pg_ok"] = lambda settings: settings.postgres_port == 55433 and "db" in started
    state["det"] = {"claude": True}
    env.parent.mkdir(parents=True)
    env.write_text("POSTGRES_USER=me\nPOSTGRES_PASSWORD=theirs\n", encoding="utf-8")
    res = runner.invoke(app, ["init", "--yes", "--no-demo", "--env", str(env)])
    assert res.exit_code == 0, res.output
    assert "another Postgres answers on port 5432" in res.output
    assert started["db"]["POSTGRES_PORT"] == "55433"
    assert started["db"]["POSTGRES_USER"] == "ontology"
    text = env.read_text(encoding="utf-8")
    assert "POSTGRES_PORT=55433\n" in text and "POSTGRES_USER=ontology\n" in text
    assert "ONTOLOGY_COMPOSE_SERVICES=db\n" in text
    assert "theirs" not in res.output  # passwords are never shown
    assert calls["pg_ports"][0] == 5432 and calls["pg_ports"][-1] == 55433


def test_init_docker_down_names_how_to_start_it(fakes):
    calls, state, env = fakes
    state["docker"] = "daemon_down"
    state["pg_ok"] = False
    res = runner.invoke(app, ["init", "--yes", "--env", str(env)])
    assert res.exit_code == 2
    assert "Docker is installed but not running" in res.output
    assert "sudo systemctl start docker" in res.output  # the fixture's OS is Linux
    assert calls["compose"] == []


def test_init_compose_failure_falls_back_to_the_fixes(fakes):
    calls, state, env = fakes
    state["docker"] = "ready"
    state["compose_fails"] = True
    state["pg_ok"] = False
    res = runner.invoke(app, ["init", "--yes", "--env", str(env)])
    assert res.exit_code == 2
    assert "boom" in res.output and "POSTGRES_HOST" in res.output
    assert not env.exists()  # nothing recorded for a container that did not start


def test_init_remote_postgres_is_never_replaced(fakes, monkeypatch):
    calls, state, env = fakes
    monkeypatch.setenv("POSTGRES_HOST", "db.example.com")
    state["docker"] = "ready"
    state["pg_ok"] = False
    res = runner.invoke(app, ["init", "--yes", "--env", str(env)])
    assert res.exit_code == 2 and calls["compose"] == []


def test_init_prefers_the_host_ollama_over_a_container(fakes):
    calls, state, env = fakes
    state["docker"] = "ready"
    state["det"] = {"ollama": True}
    res = runner.invoke(app, ["init", "--yes", "--no-demo", "--env", str(env)])
    assert res.exit_code == 0, res.output
    assert calls["compose"] == []
    assert "ONTOLOGY_COMPOSE_SERVICES" not in env.read_text().replace(
        "# ONTOLOGY_COMPOSE_SERVICES=", ""
    )


def test_init_starts_the_bundled_ollama_on_a_free_port(fakes):
    calls, state, env = fakes
    state["docker"] = "ready"
    state["os"] = "Darwin"
    state["listening"] = {11434}  # something that is not Ollama
    state["det"] = {"ollama": False}  # nothing answers /api/tags
    res = runner.invoke(app, ["init", "--yes", "--provider", "ollama", "--env", str(env)])
    assert res.exit_code == 0, res.output
    assert calls["compose"][0][:2] == (["ollama"], ["ollama"])
    assert calls["compose"][0][2]["ONTOLOGY_OLLAMA_PORT"] == "11435"
    text = env.read_text(encoding="utf-8")
    assert "ONTOLOGY_OLLAMA_ENDPOINT=http://localhost:11435/v1\n" in text
    assert "ONTOLOGY_COMPOSE_SERVICES=ollama\n" in text
    assert "runs on the CPU on macOS" in res.output and "very slow" in res.output
    assert "bundled Ollama in Docker" in res.output


def test_init_container_ollama_warning_is_milder_for_embeddings_only(fakes):
    calls, state, env = fakes
    state["docker"] = "ready"
    state["os"] = "Darwin"
    state["det"] = {"ollama": False, "claude": True}
    res = runner.invoke(app, ["init", "--yes", "--no-demo", "--env", str(env)])
    assert res.exit_code == 0, res.output
    assert calls["compose"][0][2]["ONTOLOGY_OLLAMA_PORT"] == "11434"
    assert "fine for embeddings" in res.output and "very slow" not in res.output
    assert "ONTOLOGY_OLLAMA_ENDPOINT=" not in env.read_text().replace(
        "# ONTOLOGY_OLLAMA_ENDPOINT=", ""
    )


def test_init_without_ollama_or_docker_stops_with_both_hints(fakes):
    calls, state, env = fakes
    state["det"] = {"ollama": False, "claude": True}
    res = runner.invoke(app, ["init", "--yes", "--env", str(env)])
    assert res.exit_code == 2
    assert "install Ollama" in res.output and "install Docker" in res.output
    assert calls["setup"] == []


def test_init_no_demo_skips_the_sample(fakes):
    calls, state, env = fakes
    res = runner.invoke(app, ["init", "--yes", "--no-demo", "--env", str(env)])
    assert res.exit_code == 0, res.output
    assert calls["demo"] == [] and "skip  quickstart sample" in res.output
    assert res.output.rstrip().endswith("next: uv run onto demo")


def test_init_skips_an_already_built_sample_unless_asked(fakes):
    calls, state, env = fakes
    state["built"] = True
    res = runner.invoke(app, ["init", "--yes", "--env", str(env)])
    assert res.exit_code == 0 and calls["demo"] == []
    assert "already built" in res.output
    res = runner.invoke(app, ["init", "--yes", "--demo", "--env", str(env)])
    assert res.exit_code == 0 and calls["demo"] == [True]


def test_init_interactive_demo_question_defaults_to_yes(fakes):
    calls, state, env = fakes
    state["det"] = {"claude": True}
    # provider default, model default, no docs, demo: Enter
    res = runner.invoke(app, ["init", "--env", str(env)], input="\n\nn\n\n")
    assert res.exit_code == 0, res.output
    assert "Build the quickstart sample now" in res.output
    assert calls["demo"] == [False]  # interactive: demo asks before replacing sources


def test_init_service_check_failure_stops_before_the_sample(fakes):
    from ontology.doctor import Check

    calls, state, env = fakes
    state["checks"] = [
        Check("postgres", "OK", "x"),
        Check("ollama", "FAIL", "models missing: bge-m3", "uv run onto setup"),
    ]
    res = runner.invoke(app, ["init", "--yes", "--env", str(env)])
    assert res.exit_code == 1
    assert "models missing: bge-m3" in res.output and "a service check failed" in res.output
    assert calls["demo"] == []


def test_init_summary_shows_the_ui_and_how_to_bring_your_own_data(fakes):
    calls, state, env = fakes
    res = runner.invoke(app, ["init", "--yes", "--env", str(env)])
    assert res.exit_code == 0, res.output
    for text in (
        "http://127.0.0.1:7800/ui/",
        "uv run onto source add ~/company/docs --name docs --kind documents",
        "uv run onto source add sales.xlsx --name sales",
        "uv run onto source add postgresql://user@host:5432/erp --name erp",
        "uv run onto build",
        "http://127.0.0.1:7800/ui/sources",
    ):
        assert text in res.output, text


def test_init_services_runs_up_then_the_checks(isolated_env, monkeypatch):
    from ontology import doctor
    from ontology.doctor import Check

    order = []
    monkeypatch.setattr(cli, "up", lambda: order.append("up"))
    monkeypatch.setattr(
        doctor, "check_postgres", lambda s: [Check("postgres", "OK", "pg"), Check("db", "OK")]
    )
    monkeypatch.setattr(doctor, "check_ollama", lambda s: Check("ollama", "OK", "ol"))
    monkeypatch.setattr(doctor, "check_chat_route", lambda s: Check("chat route", "OK", "r"))
    checks = cli._init_services()
    assert order == ["up"]
    assert [c.name for c in checks] == ["postgres", "ollama", "chat route"]


# --- up / down with recorded containers ---------------------------------------------------


class _FakeSupervisor:
    events: list = []

    @classmethod
    def from_settings(cls, settings, echo=None):
        return cls()

    def up(self):
        self.events.append("supervisor up")

    def down(self):
        self.events.append("supervisor down")


@pytest.fixture
def compose_fakes(isolated_env, monkeypatch):
    from ontology import containers
    from ontology.engine import supervisor

    events: list = []
    _FakeSupervisor.events = events
    state = {"docker": "ready"}
    monkeypatch.setattr(supervisor, "Supervisor", _FakeSupervisor)
    monkeypatch.setattr(containers, "docker_status", lambda **kw: state["docker"])
    monkeypatch.setattr(
        containers,
        "compose_up",
        lambda services, **kw: events.append(("compose up", list(services), kw.get("env"))),
    )
    monkeypatch.setattr(
        containers,
        "compose_down",
        lambda services, **kw: events.append(("compose stop", list(services))),
    )
    return events, state


def test_up_starts_recorded_containers_first(compose_fakes, monkeypatch):
    events, _state = compose_fakes
    monkeypatch.setenv("ONTOLOGY_COMPOSE_SERVICES", "db,ollama")
    monkeypatch.setenv("POSTGRES_PORT", "55432")
    res = runner.invoke(app, ["up"])
    assert res.exit_code == 0, res.output
    assert events[0][:2] == ("compose up", ["db", "ollama"])
    assert events[0][2]["POSTGRES_PORT"] == "55432"
    assert events[1] == "supervisor up"
    assert "containers: db, ollama running" in res.output


def test_up_without_recorded_containers_never_calls_docker(compose_fakes):
    events, state = compose_fakes
    state["docker"] = "missing"
    res = runner.invoke(app, ["up"])
    assert res.exit_code == 0, res.output
    assert events == ["supervisor up"]


def test_up_called_as_a_function_starts_every_role(compose_fakes):
    """`init` and `demo` call `up()` directly: the Typer default of --role is then an
    OptionInfo, not "all"."""
    events, _state = compose_fakes
    cli.up()
    assert events == ["supervisor up"]


def test_up_fails_clearly_when_docker_is_down(compose_fakes, monkeypatch):
    events, state = compose_fakes
    state["docker"] = "daemon_down"
    monkeypatch.setenv("ONTOLOGY_COMPOSE_SERVICES", "db")
    res = runner.invoke(app, ["up"])
    assert res.exit_code == 1
    assert "need Docker, which is not running" in res.output and "start Docker" in res.output
    assert events == []


def test_stop_leaves_containers_unless_asked(compose_fakes, monkeypatch):
    events, _state = compose_fakes
    monkeypatch.setenv("ONTOLOGY_COMPOSE_SERVICES", "db")
    res = runner.invoke(app, ["stop"])
    assert res.exit_code == 0 and events == ["supervisor down"]
    events.clear()
    res = runner.invoke(app, ["stop", "--containers"])
    assert res.exit_code == 0, res.output
    assert events == ["supervisor down", ("compose stop", ["db"])]
    assert "volumes kept" in res.output
    events.clear()
    res = runner.invoke(app, ["down", "--containers"])
    assert res.exit_code == 0 and events[-1] == ("compose stop", ["db"])


def test_down_containers_with_nothing_recorded(compose_fakes):
    events, _state = compose_fakes
    res = runner.invoke(app, ["down", "--containers"])
    assert res.exit_code == 0 and events == ["supervisor down"]
    assert "none recorded" in res.output


def test_demo_fast_builds_inside_a_replay_scope_and_loads_the_eval_set(
    demo_env, isolated_env, monkeypatch
):
    from ontology import cli_ops
    from ontology.config import Settings
    from ontology.web.providers import replay

    seen: dict = {}
    home = Settings.from_env().home

    def fake_build(source, resume, no_cache):
        scope = replay.active_scope(home)
        seen["scope"] = scope.set_name if scope else None

    class FakeService:
        def call(self, method, path, **kw):
            seen["eval"] = (method, path, kw)

    monkeypatch.setattr(cli, "build", fake_build)
    monkeypatch.setattr(cli_ops, "_service", lambda: FakeService())
    res = CliRunner().invoke(app, ["demo", "--no-open", "--fast"])
    assert res.exit_code == 0, res.output
    assert seen["scope"] == "quickstart"
    assert seen["eval"] == ("POST", "/eval/sample", {"json": {"set": "quickstart"}})
    assert "recorded answers used" in res.output
    assert replay.active_scope(home) is None
    seen.clear()  # without --fast: no scope, no eval call
    assert CliRunner().invoke(app, ["demo", "--no-open", "--replace"]).exit_code == 0
    assert seen["scope"] is None and "eval" not in seen
