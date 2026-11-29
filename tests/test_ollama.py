# SPDX-License-Identifier: MIT
import json
import subprocess

import httpx
import pytest

from ontology.engine import ollama
from ontology.engine.ollama import NEW1, NEW2, OLD1, OLD2, TemplatePatchError

BASE_TEMPLATE = "{{- range $i, $_ := .Messages }}\n" + OLD1 + "\nmiddle\n" + OLD2 + "{{ end }}\n"


def test_patch_replaces_both_think_switches():
    patched = ollama.patch_no_think_template(BASE_TEMPLATE)
    assert OLD1 not in patched and OLD2 not in patched
    assert NEW1 in patched and NEW2 in patched
    assert "$.IsThinkSet" not in patched
    assert '" "}}/think' not in patched


@pytest.mark.parametrize("missing", [OLD1, OLD2])
def test_patch_fails_loudly_when_a_pattern_is_absent(missing):
    with pytest.raises(TemplatePatchError, match="template changed"):
        ollama.patch_no_think_template(BASE_TEMPLATE.replace(missing, ""))


def test_patch_rejects_duplicate_patterns():
    with pytest.raises(TemplatePatchError):
        ollama.patch_no_think_template(BASE_TEMPLATE + OLD1)


def test_modelfile_has_base_ctx_and_template():
    text = ollama.build_modelfile("qwen3:8b", BASE_TEMPLATE, num_ctx=16384)
    lines = text.splitlines()
    assert lines[0] == "FROM qwen3:8b"
    assert lines[1] == "PARAMETER num_ctx 16384"
    assert lines[2].startswith('TEMPLATE """')
    assert text.rstrip().endswith('"""')
    assert NEW1 in text and OLD1 not in text


def test_modelfile_rejects_triple_quotes():
    with pytest.raises(TemplatePatchError):
        ollama.build_modelfile("b", BASE_TEMPLATE + '"""', num_ctx=1)


def test_has_model_accepts_latest_suffix():
    names = {"bge-m3:latest", "openai/qwen3:8b"}
    assert ollama.has_model(names, "bge-m3")
    assert ollama.has_model(names, "openai/qwen3:8b")
    assert not ollama.has_model(names, "qwen3:8b")


class _Runner:
    def __init__(self, template=BASE_TEMPLATE):
        self.calls = []
        self.template = template
        self.modelfile = None

    def __call__(self, argv, **kw):
        self.calls.append(argv[:3])
        if argv[1] == "show":
            return subprocess.CompletedProcess(argv, 0, stdout=self.template, stderr="")
        if argv[1] == "create":
            with open(argv[argv.index("-f") + 1]) as fh:
                self.modelfile = fh.read()
        return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")


def _transport(names, completion_tokens=2):
    def handler(request):
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": n} for n in names]})
        assert request.url.path == "/v1/chat/completions"
        body = json.loads(request.content)
        assert body["model"] == "openai/qwen3:8b"
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "pong"}}],
                "usage": {"completion_tokens": completion_tokens},
            },
        )

    return httpx.MockTransport(handler)


def _setup(names, runner, *, force=False, tokens=2):
    client = httpx.Client(transport=_transport(names, tokens))
    return ollama.setup_ollama(
        endpoint="http://localhost:11434/v1",
        base="qwen3:8b",
        alias="openai/qwen3:8b",
        embed="bge-m3",
        num_ctx=16384,
        force=force,
        run=runner,
        client=client,
        echo=lambda _m: None,
        http=False,
    )


def test_setup_pulls_missing_models_and_creates_alias():
    runner = _Runner()
    result = _setup(set(), runner)
    assert ["ollama", "pull", "qwen3:8b"] in runner.calls
    assert ["ollama", "pull", "bge-m3"] in runner.calls
    assert ["ollama", "create", "openai/qwen3:8b"] in runner.calls
    assert "PARAMETER num_ctx 16384" in runner.modelfile and NEW2 in runner.modelfile
    assert result.created and result.completion_tokens == 2


def test_setup_is_idempotent_but_still_verifies():
    runner = _Runner()
    result = _setup({"qwen3:8b", "bge-m3:latest", "openai/qwen3:8b"}, runner)
    assert runner.calls == []
    assert not result.created and result.answer == "pong"


def test_setup_force_recreates():
    runner = _Runner()
    _setup({"qwen3:8b", "bge-m3:latest", "openai/qwen3:8b"}, runner, force=True)
    assert [c[1] for c in runner.calls] == ["show", "create"]


def test_setup_fails_when_thinking_is_still_on():
    with pytest.raises(ollama.OllamaSetupError, match="completion_tokens 180"):
        _setup({"qwen3:8b", "bge-m3:latest", "openai/qwen3:8b"}, _Runner(), tokens=180)


def test_setup_surfaces_template_drift():
    with pytest.raises(TemplatePatchError):
        _setup({"qwen3:8b", "bge-m3:latest"}, _Runner(template="{{ .Prompt }}"))


# --- the HTTP path (no `ollama` CLI, or Ollama in a container) --------------------------


class _HttpOllama:
    """A fake Ollama HTTP API: /api/tags, /api/pull (streamed), /api/show, /api/create."""

    def __init__(self, names=(), *, template=BASE_TEMPLATE, pull_error=None, create_error=None):
        self.names = set(names)
        self.template = template
        self.pull_error = pull_error
        self.create_error = create_error
        self.requests: list[tuple[str, dict]] = []

    def handler(self, request):
        path = request.url.path
        body = json.loads(request.content) if request.content else {}
        self.requests.append((path, body))
        if path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": n} for n in self.names]})
        if path == "/api/pull":
            lines = [{"status": "pulling manifest"}]
            if self.pull_error:
                lines.append({"error": self.pull_error})
            else:
                lines += [
                    {"status": "downloading", "digest": "sha256:a", "total": 100, "completed": 0},
                    {"status": "downloading", "digest": "sha256:a", "total": 100, "completed": 55},
                    {"status": "downloading", "digest": "sha256:a", "total": 100, "completed": 100},
                    {"status": "success"},
                ]
                self.names.add(body["model"])
            text = "\n".join(json.dumps(x) for x in lines) + "\n"
            return httpx.Response(200, content=text.encode())
        if path == "/api/show":
            return httpx.Response(200, json={"template": self.template})
        if path == "/api/create":
            if self.create_error:
                return httpx.Response(400, json={"error": self.create_error})
            self.names.add(body["model"])
            return httpx.Response(200, json={"status": "success"})
        assert path == "/v1/chat/completions"
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "pong"}}], "usage": {"completion_tokens": 2}},
        )

    def client(self):
        return httpx.Client(transport=httpx.MockTransport(self.handler))


def _no_runner(argv, **kw):
    raise AssertionError(f"the CLI must not run on the HTTP path: {argv}")


def test_http_setup_pulls_with_progress_and_creates_the_alias_with_structured_fields():
    fake = _HttpOllama()
    lines: list[str] = []
    result = ollama.setup_ollama(
        endpoint="http://localhost:11435/v1",
        base="qwen3:8b",
        alias="openai/qwen3:8b",
        embed="bge-m3",
        num_ctx=16384,
        run=_no_runner,
        client=fake.client(),
        echo=lines.append,
        http=True,
    )
    assert result.created and result.pulled == ("qwen3:8b", "bge-m3")
    pulls = [b["model"] for p, b in fake.requests if p == "/api/pull"]
    assert pulls == ["qwen3:8b", "bge-m3"]
    assert any("qwen3:8b: downloading 55%" in x for x in lines)
    assert any("100%" in x for x in lines)
    create = next(b for p, b in fake.requests if p == "/api/create")
    assert create["model"] == "openai/qwen3:8b" and create["from"] == "qwen3:8b"
    assert create["parameters"] == {"num_ctx": 16384}
    assert NEW1 in create["template"] and NEW2 in create["template"]
    assert OLD1 not in create["template"]
    assert ("/api/show", {"model": "qwen3:8b"}) in fake.requests


def test_http_pull_fails_on_an_error_line():
    fake = _HttpOllama(pull_error="pull model manifest: file does not exist")
    with pytest.raises(ollama.OllamaSetupError, match="file does not exist"):
        ollama.pull_models(
            "http://localhost:11434/v1",
            ["nope:1b"],
            run=_no_runner,
            client=fake.client(),
            echo=lambda _m: None,
            http=True,
        )


def test_http_create_error_is_surfaced():
    fake = _HttpOllama({"qwen3:8b", "bge-m3:latest"}, create_error="invalid template")
    with pytest.raises(ollama.OllamaSetupError, match="creating openai/qwen3:8b failed"):
        ollama.setup_ollama(
            endpoint="http://localhost:11434/v1",
            run=_no_runner,
            client=fake.client(),
            echo=lambda _m: None,
            http=True,
        )


def test_http_path_is_chosen_without_the_cli(monkeypatch):
    monkeypatch.setattr(ollama.shutil, "which", lambda name: None)
    assert ollama.use_http(None) is True
    monkeypatch.setattr(ollama.shutil, "which", lambda name: "/usr/local/bin/ollama")
    assert ollama.use_http(None) is False
    assert ollama.use_http(True) is True  # the container flag wins over the PATH


def test_cli_path_points_ollama_host_at_the_endpoint():
    seen = {}

    def runner(argv, **kw):
        seen["env"] = kw.get("env") or {}
        seen["timeout"] = kw.get("timeout")
        return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

    client = httpx.Client(transport=_transport(set()))
    ollama.pull_models(
        "http://localhost:11500/v1",
        ["bge-m3"],
        run=runner,
        client=client,
        echo=lambda _m: None,
        http=False,
    )
    assert seen["env"]["OLLAMA_HOST"] == "http://localhost:11500"
    assert seen["timeout"]
