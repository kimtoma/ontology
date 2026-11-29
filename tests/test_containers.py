# SPDX-License-Identifier: MIT
"""ontology/containers.py with a fake runner (never runs docker)."""

import subprocess

import pytest

from ontology import containers
from ontology.config import Settings


class _Runner:
    def __init__(self, codes=None, stderr="", timeout=False):
        self.calls: list[tuple[list[str], dict]] = []
        self.codes = codes or {}
        self.stderr = stderr
        self.timeout = timeout

    def __call__(self, argv, **kw):
        self.calls.append((argv, kw))
        if self.timeout:
            raise subprocess.TimeoutExpired(argv, kw.get("timeout"))
        key = next((k for k in self.codes if k in " ".join(argv)), None)
        code = self.codes.get(key, 0)
        return subprocess.CompletedProcess(argv, code, stdout="", stderr=self.stderr)


def test_docker_status_missing_down_ready():
    assert containers.docker_status(run=_Runner(), which=lambda n: None) == "missing"
    down = _Runner({"info": 1})
    assert containers.docker_status(run=down, which=lambda n: "/x/docker") == "daemon_down"
    assert down.calls[0][1]["timeout"]  # every call has a timeout
    ready = _Runner()
    assert containers.docker_status(run=ready, which=lambda n: "/x/docker") == "ready"
    hung = _Runner(timeout=True)
    assert containers.docker_status(run=hung, which=lambda n: "/x/docker") == "daemon_down"


def test_compose_available():
    assert containers.compose_available(run=_Runner())
    assert not containers.compose_available(run=_Runner({"compose version": 1}))


def test_compose_up_argv_profiles_and_env(tmp_path):
    run = _Runner()
    containers.compose_up(
        ["ollama"], env={"ONTOLOGY_OLLAMA_PORT": "11435", "POSTGRES_PORT": "5432"}, run=run
    )
    argv, kw = run.calls[0]
    assert argv[:2] == ["docker", "compose"]
    assert argv[argv.index("-f") + 1] == str(containers.COMPOSE_FILE)
    assert argv[argv.index("-p") + 1] == "ontology"
    assert argv[argv.index("--profile") + 1] == "ollama"
    assert argv[-4:] == ["up", "-d", "--wait", "ollama"]
    assert kw["env"]["ONTOLOGY_OLLAMA_PORT"] == "11435" and kw["timeout"]
    run = _Runner()
    containers.compose_up(["db"], run=run)
    assert "--profile" not in run.calls[0][0]


def test_compose_up_failure_carries_the_stderr_tail():
    run = _Runner({"up": 1}, stderr="pulling\nError: port is already allocated\n")
    with pytest.raises(containers.ContainerError, match="port is already allocated"):
        containers.compose_up(["db"], run=run)
    with pytest.raises(containers.ContainerError, match="did not finish"):
        containers.compose_up(["db"], run=_Runner(timeout=True))


def test_compose_down_only_stops():
    run = _Runner()
    containers.compose_down(["db", "ollama"], run=run)
    argv = run.calls[0][0]
    assert argv[-3:] == ["stop", "db", "ollama"]
    assert "down" not in argv and "-v" not in argv and "--volumes" not in argv


def test_compose_env_from_settings(tmp_path):
    settings = Settings(
        home=tmp_path,
        postgres_port=55433,
        postgres_password="pw",
        ollama_endpoint="http://localhost:11436/v1",
    )
    env = containers.compose_env(settings)
    assert env["POSTGRES_PORT"] == "55433" and env["POSTGRES_PASSWORD"] == "pw"
    assert env["ONTOLOGY_OLLAMA_PORT"] == "11436"
    assert containers.compose_env(settings, POSTGRES_PORT="1")["POSTGRES_PORT"] == "1"


def test_free_port_and_service_lists():
    taken = {55432, 55433}
    assert containers.free_port(55432, listening=lambda p: p in taken) == 55434
    with pytest.raises(containers.ContainerError):
        containers.free_port(1, limit=2, listening=lambda p: True)
    assert containers.parse_services(" db, OLLAMA ,bogus,db") == ("db", "ollama")
    assert containers.merge_services(("db",), "ollama", "db") == "db,ollama"
    assert containers.ollama_port("http://localhost/v1") == 11434


def test_docker_hint_per_os():
    assert containers.docker_hint("missing", "Darwin") == "containers.install_mac"
    assert containers.docker_hint("daemon_down", "Linux") == "containers.start_linux"
    assert containers.docker_hint("missing", "Windows") == "containers.install_other"


def test_settings_reads_compose_services(isolated_env, monkeypatch):
    monkeypatch.setenv("ONTOLOGY_COMPOSE_SERVICES", "db,ollama,nope")
    assert Settings.from_env().compose_services == ("db", "ollama")
