# SPDX-License-Identifier: MIT
"""The bundled containers (``docker-compose.yml``): Postgres 17 + pgvector (``db``) and,
under the ``ollama`` profile, Ollama (``ollama``).

``onto init`` starts them when nothing else provides Postgres/Ollama, records which ones
it started in ``ONTOLOGY_COMPOSE_SERVICES``, and ``onto up`` / ``onto down --containers``
start and stop those again. Every subprocess has a timeout; failures carry the tail of
stderr. Volumes are never removed here.
"""

from __future__ import annotations

import os
import platform
import shutil
import socket
import subprocess
from collections.abc import Callable, Iterable, Mapping
from urllib.parse import urlsplit

from ontology.config import COMPOSE_SERVICES, REPO_ROOT

COMPOSE_FILE = REPO_ROOT / "docker-compose.yml"
PROJECT = "ontology"
#: Profile of each optional service (services without one start with a plain ``up``).
SERVICE_PROFILES = {"ollama": "ollama"}
KNOWN_SERVICES = COMPOSE_SERVICES
OLLAMA_DEFAULT_PORT = 11434
#: First port tried for the bundled Postgres when the configured one belongs to another
#: server (and for Ollama when 11434 is taken by something that is not Ollama).
PG_FALLBACK_PORT = 55432
OLLAMA_FALLBACK_PORT = 11435
LOCAL_HOSTS = ("", "localhost", "127.0.0.1", "::1")

INFO_TIMEOUT_S = 20.0
#: ``up --wait`` may pull an image first (pgvector ~150 MB, ollama ~1-2 GB).
UP_TIMEOUT_S = 900.0
DOWN_TIMEOUT_S = 120.0

Runner = Callable[..., subprocess.CompletedProcess]


class ContainerError(RuntimeError):
    pass


def _tail(proc: subprocess.CompletedProcess | None, lines: int = 3) -> str:
    if proc is None:
        return ""
    text = (proc.stderr or proc.stdout or "").strip()
    return " | ".join(text.splitlines()[-lines:])


def _call(run: Runner, argv: list[str], *, timeout: float, env=None):
    """*argv* through *run*; None when docker is missing or the call timed out."""
    try:
        return run(argv, text=True, capture_output=True, timeout=timeout, env=env)
    except (FileNotFoundError, PermissionError):
        return None
    except subprocess.TimeoutExpired:
        return None


def docker_status(
    *, run: Runner = subprocess.run, which: Callable[[str], str | None] = shutil.which
) -> str:
    """``missing`` (no docker CLI), ``daemon_down`` (CLI but ``docker info`` fails) or
    ``ready``."""
    if which("docker") is None:
        return "missing"
    proc = _call(run, ["docker", "info", "--format", "{{.ServerVersion}}"], timeout=INFO_TIMEOUT_S)
    if proc is None or proc.returncode != 0:
        return "daemon_down"
    return "ready"


def compose_available(*, run: Runner = subprocess.run) -> bool:
    """The ``docker compose`` (v2) plugin answers."""
    proc = _call(run, ["docker", "compose", "version"], timeout=INFO_TIMEOUT_S)
    return proc is not None and proc.returncode == 0


def is_local_host(host: str | None) -> bool:
    return (host or "").strip().lower() in LOCAL_HOSTS


def port_listening(port: int, host: str = "127.0.0.1", timeout: float = 0.5) -> bool:
    """Something accepts TCP connections on *host*:*port*."""
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except OSError:
        return False


def free_port(
    start: int, *, limit: int = 100, listening: Callable[[int], bool] | None = None
) -> int:
    """The first port from *start* on which nothing listens, never above 65535 (the
    real probe raises OverflowError, not OSError, for a port out of range)."""
    listening = listening or port_listening
    end = min(start + limit, 65536)
    for port in range(start, end):
        if not listening(port):
            return port
    raise ContainerError(f"no free port in {start}-{max(start, end - 1)}")


def ollama_port(endpoint: str) -> int:
    """The port of an Ollama endpoint URL (default 11434)."""
    try:
        return urlsplit(endpoint).port or OLLAMA_DEFAULT_PORT
    except ValueError:
        return OLLAMA_DEFAULT_PORT


def ollama_endpoint_for(port: int) -> str:
    return f"http://localhost:{port}/v1"


def compose_env(settings, **overrides: str) -> dict[str, str]:
    """The variables ``docker-compose.yml`` interpolates, from *settings* (explicit, so a
    ``--env`` file elsewhere or the shell decide, not the repo's own ``.env``)."""
    values = {
        "POSTGRES_USER": settings.postgres_user,
        "POSTGRES_PASSWORD": settings.postgres_password,
        "POSTGRES_DATABASE": settings.postgres_database,
        "POSTGRES_PORT": str(settings.postgres_port),
        "ONTOLOGY_OLLAMA_PORT": str(ollama_port(settings.ollama_endpoint)),
    }
    values.update({k: str(v) for k, v in overrides.items()})
    return values


def _base(profiles: Iterable[str]) -> list[str]:
    argv = ["docker", "compose", "-f", str(COMPOSE_FILE), "-p", PROJECT]
    for profile in dict.fromkeys(profiles):
        argv += ["--profile", profile]
    return argv


def profiles_for(services: Iterable[str]) -> list[str]:
    return [SERVICE_PROFILES[s] for s in services if s in SERVICE_PROFILES]


def _env(env: Mapping[str, str] | None) -> dict[str, str]:
    return {**os.environ, **(env or {})}


def compose_up(
    services: Iterable[str],
    *,
    profiles: Iterable[str] = (),
    env: Mapping[str, str] | None = None,
    run: Runner = subprocess.run,
    timeout: float = UP_TIMEOUT_S,
) -> None:
    """``docker compose up -d --wait <services>``: returns once they are healthy."""
    services = list(services)
    argv = [*_base([*profiles, *profiles_for(services)]), "up", "-d", "--wait", *services]
    try:
        proc = run(argv, text=True, capture_output=True, timeout=timeout, env=_env(env))
    except FileNotFoundError as exc:
        raise ContainerError("`docker` not found on PATH") from exc
    except subprocess.TimeoutExpired as exc:
        raise ContainerError(
            f"`docker compose up {' '.join(services)}` did not finish within {timeout:.0f}s"
        ) from exc
    if proc.returncode != 0:
        raise ContainerError(
            f"`docker compose up {' '.join(services)}` failed (exit {proc.returncode}): "
            f"{_tail(proc) or 'no output'}"
        )


def compose_down(
    services: Iterable[str],
    *,
    profiles: Iterable[str] = (),
    env: Mapping[str, str] | None = None,
    run: Runner = subprocess.run,
    timeout: float = DOWN_TIMEOUT_S,
) -> None:
    """``docker compose stop <services>``: the containers stop; containers and volumes
    (the database, the pulled models) stay, so ``compose_up`` brings them back."""
    services = list(services)
    argv = [*_base([*profiles, *profiles_for(services)]), "stop", *services]
    try:
        proc = run(argv, text=True, capture_output=True, timeout=timeout, env=_env(env))
    except FileNotFoundError as exc:
        raise ContainerError("`docker` not found on PATH") from exc
    except subprocess.TimeoutExpired as exc:
        raise ContainerError(
            f"`docker compose stop {' '.join(services)}` did not finish within {timeout:.0f}s"
        ) from exc
    if proc.returncode != 0:
        raise ContainerError(
            f"`docker compose stop {' '.join(services)}` failed (exit {proc.returncode}): "
            f"{_tail(proc) or 'no output'}"
        )


def parse_services(raw: str | None) -> tuple[str, ...]:
    """``ONTOLOGY_COMPOSE_SERVICES`` (comma list) -> known service names, in order."""
    names = [s.strip().lower() for s in (raw or "").split(",")]
    return tuple(dict.fromkeys(s for s in names if s in KNOWN_SERVICES))


def merge_services(current: Iterable[str], *added: str) -> str:
    return ",".join(parse_services(",".join([*current, *added])))


def system() -> str:
    return platform.system()


def docker_hint(status: str, os_name: str | None = None) -> str:
    """How to install (``missing``) or start (``daemon_down``) Docker on this OS: the
    message key and its arguments are resolved by the caller's i18n."""
    os_name = os_name or system()
    family = "mac" if os_name == "Darwin" else "linux" if os_name == "Linux" else "other"
    return f"containers.{'install' if status == 'missing' else 'start'}_{family}"
