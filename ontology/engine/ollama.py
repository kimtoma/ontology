# SPDX-License-Identifier: MIT
"""Local Ollama setup for the ``ollama`` model profile (part of ``onto setup``).

The profile talks to an alias model, ``openai/qwen3:8b``, built from ``qwen3:8b`` with:

* ``PARAMETER num_ctx 16384`` (Ollama's default context is 4096), and
* a chat template whose Qwen3 thinking switch is forced off. Upstream cannot ask for
  that per request (ChatNVIDIA cannot send ``reasoning_effort``; ``think`` is ignored on
  ``/v1``), and hidden thinking costs ~200 tokens per call at ~19 tok/s.

The ``openai/`` prefix makes upstream build a ``ChatOpenAI`` client, the only path that
honours ``LLM_INVOKE_TIMEOUT_S`` (``auto_ontology/utils/llm_invoke.py:228-253``).
Upstream sends the model name verbatim and Ollama resolves the alias as-is.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

import httpx

DEFAULT_BASE_MODEL = "qwen3:8b"
DEFAULT_ALIAS = "openai/qwen3:8b"
DEFAULT_NUM_CTX = 16384
#: A no-think answer to the probe below is "pong" (~2 tokens); thinking costs 150+.
MAX_PROBE_COMPLETION_TOKENS = 8
PROBE_PROMPT = "Reply with the single word pong."
PROBE_TIMEOUT_S = 180.0
#: HTTP model management (no ``ollama`` CLI, or Ollama in a container): a pull streams
#: progress lines; no line for this long means the pull hangs.
PULL_READ_TIMEOUT_S = 600.0
CREATE_TIMEOUT_S = 600.0
CLI_TIMEOUT_S = 3600.0

# Exact fragments of `ollama show qwen3:8b --template` that switch thinking on/off.
OLD1 = """{{- if and $.IsThinkSet (eq $i $lastUserIdx) }}
   {{- if $.Think -}}
      {{- " "}}/think
   {{- else -}}
      {{- " "}}/no_think
   {{- end -}}
{{- end }}<|im_end|>"""
NEW1 = """{{- if eq $i $lastUserIdx }}{{- " "}}/no_think{{- end }}<|im_end|>"""

OLD2 = """{{ if and $.IsThinkSet (not $.Think) -}}
<think>

</think>

{{ end -}}"""
NEW2 = """<think>

</think>

"""

Runner = Callable[..., subprocess.CompletedProcess]


class TemplatePatchError(RuntimeError):
    pass


class OllamaSetupError(RuntimeError):
    pass


def patch_no_think_template(template: str) -> str:
    """Return *template* with Qwen3 thinking disabled unconditionally.

    Raises :class:`TemplatePatchError` unless each switch occurs exactly once: anything
    else means the base model's template changed and the patch must be re-derived.
    """
    for label, old in (("user-turn /think switch", OLD1), ("empty <think> block", OLD2)):
        count = template.count(old)
        if count != 1:
            raise TemplatePatchError(
                f"base model template changed: expected the {label} exactly once, found "
                f"{count}. Re-derive the patch in ontology/engine/ollama.py from "
                "`ollama show <base> --template`."
            )
    return template.replace(OLD1, NEW1).replace(OLD2, NEW2)


def build_modelfile(base: str, template: str, *, num_ctx: int) -> str:
    """Modelfile for the no-think alias (*template* is the unpatched base template)."""
    patched = patch_no_think_template(template)
    if '"""' in patched:
        raise TemplatePatchError('base template contains """; cannot embed it in a Modelfile')
    return f'FROM {base}\nPARAMETER num_ctx {num_ctx}\nTEMPLATE """{patched}"""\n'


def root_url(endpoint: str) -> str:
    return endpoint.rstrip("/").removesuffix("/v1")


def has_model(names: Iterable[str], model: str) -> bool:
    names = set(names)
    return model in names or f"{model}:latest" in names


def list_models(endpoint: str, client: httpx.Client | None = None) -> set[str]:
    url = f"{root_url(endpoint)}/api/tags"
    resp = (client or httpx).get(url, timeout=5.0)
    resp.raise_for_status()
    return {m.get("name", "") for m in resp.json().get("models", [])}


def chat_probe(
    endpoint: str,
    model: str,
    *,
    client: httpx.Client | None = None,
    timeout: float = PROBE_TIMEOUT_S,
) -> tuple[str, int]:
    """One OpenAI-compatible chat call; returns (answer, usage.completion_tokens)."""
    resp = (client or httpx).post(
        f"{root_url(endpoint)}/v1/chat/completions",
        json={
            "model": model,
            "messages": [{"role": "user", "content": PROBE_PROMPT}],
            "max_tokens": 256,
            "temperature": 0,
        },
        headers={"Authorization": "Bearer ollama"},
        timeout=timeout,
    )
    resp.raise_for_status()
    body = resp.json()
    answer = (body["choices"][0]["message"].get("content") or "").strip()
    return answer, int(body.get("usage", {}).get("completion_tokens", -1))


STRUCTURED_PROBE_PROMPT = "Return a JSON object whose field answer is the word pong."
STRUCTURED_PROBE_SCHEMA = {
    "type": "object",
    "properties": {"answer": {"type": "string"}},
    "required": ["answer"],
    "additionalProperties": False,
}


def structured_probe(
    endpoint: str,
    model: str,
    *,
    no_think: bool,
    client: httpx.Client | None = None,
    timeout: float = PROBE_TIMEOUT_S,
) -> tuple[dict | None, str, int]:
    """A json_schema chat call shaped like upstream's ChatOpenAI structured output, with
    the body the service's /v1 passthrough would forward (``prepare_chat_payload``).

    Returns (parsed object or None if the content is not bare JSON, raw content,
    usage.completion_tokens).
    """
    import json

    from ontology.web.providers.ollama import prepare_chat_payload

    body = prepare_chat_payload(
        {
            "model": model,
            "messages": [{"role": "user", "content": STRUCTURED_PROBE_PROMPT}],
            "max_tokens": 256,
            "temperature": 0,
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "Ping", "schema": STRUCTURED_PROBE_SCHEMA, "strict": True},
            },
        },
        no_think=no_think,
    )
    resp = (client or httpx).post(
        f"{root_url(endpoint)}/v1/chat/completions",
        json=body,
        headers={"Authorization": "Bearer ollama"},
        timeout=timeout,
    )
    resp.raise_for_status()
    data = resp.json()
    content = (data["choices"][0]["message"].get("content") or "").strip()
    tokens = int(data.get("usage", {}).get("completion_tokens", -1))
    try:
        parsed = json.loads(content)
    except ValueError:
        parsed = None
    return (parsed if isinstance(parsed, dict) else None), content, tokens


@dataclass(frozen=True)
class SetupResult:
    alias: str
    created: bool
    pulled: tuple[str, ...]
    answer: str
    completion_tokens: int


def _run(run: Runner, argv: list[str], *, endpoint: str | None = None, **kw):
    if endpoint is not None:
        # the CLI talks to OLLAMA_HOST (default localhost:11434): point it at the endpoint
        # Ontology uses, which may be another port or a container
        kw.setdefault("env", {**os.environ, "OLLAMA_HOST": root_url(endpoint)})
    kw.setdefault("timeout", CLI_TIMEOUT_S)
    try:
        proc = run(argv, text=True, capture_output=True, **kw)
    except FileNotFoundError as exc:
        raise OllamaSetupError(
            "`ollama` not found on PATH (install it from https://ollama.com)"
        ) from exc
    except subprocess.TimeoutExpired as exc:
        raise OllamaSetupError(f"`{' '.join(argv)}` did not finish in time") from exc
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip().splitlines()[-1:] or [""]
        raise OllamaSetupError(f"`{' '.join(argv)}` failed: {detail[0]}")
    return proc


def use_http(http: bool | None) -> bool:
    """Manage models over HTTP when asked (*http* True: Ollama runs in a container) or
    when there is no ``ollama`` CLI on PATH; else through the CLI."""
    if http is not None:
        return http
    return shutil.which("ollama") is None


def _http_error(resp: httpx.Response) -> str:
    try:
        body = resp.json()
    except ValueError:
        return resp.text.strip()[:200] or f"HTTP {resp.status_code}"
    if isinstance(body, dict) and body.get("error"):
        return str(body["error"])[:200]
    return f"HTTP {resp.status_code}"


def pull_http(
    endpoint: str,
    model: str,
    *,
    client: httpx.Client | None = None,
    echo: Callable[[str], None] = print,
) -> None:
    """``POST /api/pull`` with streamed progress lines; raises on an ``error`` line."""
    url = f"{root_url(endpoint)}/api/pull"
    timeout = httpx.Timeout(30.0, read=PULL_READ_TIMEOUT_S)
    last_step = -1
    status = ""
    try:
        with (client or httpx).stream(
            "POST", url, json={"model": model, "stream": True}, timeout=timeout
        ) as resp:
            if resp.status_code >= 400:
                resp.read()
                raise OllamaSetupError(f"pulling {model} failed: {_http_error(resp)}")
            for line in resp.iter_lines():
                if not line.strip():
                    continue
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if event.get("error"):
                    raise OllamaSetupError(f"pulling {model} failed: {event['error']}")
                status = str(event.get("status") or status)
                total, done = event.get("total"), event.get("completed")
                if total and done is not None:
                    pct = int(done * 100 / total)
                    if pct // 10 > last_step:  # one line per 10%
                        last_step = pct // 10
                        echo(f"  {model}: {status} {pct}%")
    except httpx.HTTPError as exc:
        raise OllamaSetupError(
            f"pulling {model} from {root_url(endpoint)} failed: {type(exc).__name__}"
        ) from exc
    if status != "success":
        raise OllamaSetupError(f"pulling {model} ended without success (last status {status!r})")


def show_template_http(endpoint: str, model: str, *, client: httpx.Client | None = None) -> str:
    """The chat template of *model* (``POST /api/show``)."""
    try:
        resp = (client or httpx).post(
            f"{root_url(endpoint)}/api/show", json={"model": model}, timeout=30.0
        )
    except httpx.HTTPError as exc:
        raise OllamaSetupError(f"reading the {model} template failed: {exc}") from exc
    if resp.status_code >= 400:
        raise OllamaSetupError(f"reading the {model} template failed: {_http_error(resp)}")
    template = resp.json().get("template")
    if not isinstance(template, str) or not template:
        raise OllamaSetupError(f"{model} has no chat template (POST /api/show)")
    return template


def create_alias_http(
    endpoint: str,
    alias: str,
    base: str,
    template: str,
    *,
    num_ctx: int,
    client: httpx.Client | None = None,
) -> None:
    """``POST /api/create`` with structured fields: *alias* = *base* + num_ctx + the
    no-think template (*template* is the unpatched base template)."""
    body = {
        "model": alias,
        "from": base,
        "template": patch_no_think_template(template),
        "parameters": {"num_ctx": num_ctx},
        "stream": False,
    }
    try:
        resp = (client or httpx).post(
            f"{root_url(endpoint)}/api/create", json=body, timeout=CREATE_TIMEOUT_S
        )
    except httpx.HTTPError as exc:
        raise OllamaSetupError(f"creating {alias} failed: {exc}") from exc
    if resp.status_code >= 400:
        raise OllamaSetupError(f"creating {alias} failed: {_http_error(resp)}")
    try:
        data = resp.json()
    except ValueError:
        data = {}
    if isinstance(data, dict) and data.get("error"):
        raise OllamaSetupError(f"creating {alias} failed: {data['error']}")


def _reachable_models(endpoint: str, client: httpx.Client | None) -> set[str]:
    try:
        return list_models(endpoint, client)
    except httpx.HTTPError as exc:
        raise OllamaSetupError(
            f"Ollama not reachable at {root_url(endpoint)} ({type(exc).__name__}); "
            "start it with `ollama serve`"
        ) from exc


def pull_models(
    endpoint: str,
    models: Iterable[str],
    *,
    run: Runner = subprocess.run,
    client: httpx.Client | None = None,
    echo: Callable[[str], None] = print,
    names: set[str] | None = None,
    http: bool | None = None,
) -> list[str]:
    """Pull each of *models* that Ollama does not have yet (``ollama pull``, or
    ``POST /api/pull`` per :func:`use_http`); returns those pulled."""
    if names is None:
        names = _reachable_models(endpoint, client)
    over_http = use_http(http)
    pulled: list[str] = []
    for model in dict.fromkeys(models):
        if not has_model(names, model):
            echo(f"pulling {model} ...")
            if over_http:
                pull_http(endpoint, model, client=client, echo=echo)
            else:
                _run(run, ["ollama", "pull", model], endpoint=endpoint)
            pulled.append(model)
    return pulled


def setup_ollama(
    *,
    endpoint: str,
    base: str = DEFAULT_BASE_MODEL,
    alias: str = DEFAULT_ALIAS,
    embed: str = "bge-m3",
    num_ctx: int = DEFAULT_NUM_CTX,
    force: bool = False,
    run: Runner = subprocess.run,
    client: httpx.Client | None = None,
    echo: Callable[[str], None] = print,
    http: bool | None = None,
) -> SetupResult:
    """Pull *base*/*embed* if missing, (re)build *alias*, then verify thinking is off.
    Through the ``ollama`` CLI, or the HTTP API (see :func:`use_http`)."""
    over_http = use_http(http)
    names = _reachable_models(endpoint, client)
    pulled = pull_models(
        endpoint, [base, embed], run=run, client=client, echo=echo, names=names, http=over_http
    )
    created = False
    if has_model(names, alias) and not force:
        echo(f"{alias} exists (use --force to rebuild); verifying")
    elif over_http:
        template = show_template_http(endpoint, base, client=client)
        echo(f"creating {alias} from {base} (num_ctx {num_ctx}, thinking off) ...")
        create_alias_http(endpoint, alias, base, template, num_ctx=num_ctx, client=client)
        created = True
    else:
        template = _run(run, ["ollama", "show", base, "--template"], endpoint=endpoint).stdout
        modelfile = build_modelfile(base, template, num_ctx=num_ctx)
        with tempfile.TemporaryDirectory(prefix="ontology-ollama-") as tmp:
            path = Path(tmp) / "Modelfile"
            path.write_text(modelfile, encoding="utf-8")
            echo(f"creating {alias} from {base} (num_ctx {num_ctx}, thinking off) ...")
            _run(run, ["ollama", "create", alias, "-f", str(path)], endpoint=endpoint)
        created = True
    try:
        answer, tokens = chat_probe(endpoint, alias, client=client)
    except httpx.HTTPError as exc:
        raise OllamaSetupError(f"verification call to {alias} failed: {exc}") from exc
    if tokens < 0 or tokens > MAX_PROBE_COMPLETION_TOKENS:
        raise OllamaSetupError(
            f"{alias} still thinks: completion_tokens {tokens} for {PROBE_PROMPT!r} "
            f"(max {MAX_PROBE_COMPLETION_TOKENS}); answer {answer[:60]!r}. "
            "Rebuild with --force."
        )
    return SetupResult(alias, created, tuple(pulled), answer, tokens)
