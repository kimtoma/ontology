# SPDX-License-Identifier: MIT
"""Build the public product page: `python3 site/build.py` writes site/dist/.

One Korean template (src/index.html) and one dictionary (src/en.json) give two static pages:
`/` (Korean) and `/en/` (English), plus domain-level AX discovery files (`llms.txt` and
`.well-known/mcp`). Media (screen recordings per language) is copied to `/_site/`. Text is
translated at build time by exact match of a text node or of an aria-label/alt/content
attribute; a Korean string left in the English page fails the build unless it is listed in
KEEP (sample data that really is Korean).
"""

from __future__ import annotations

import html
import json
import re
import shutil
import sys
from html.parser import HTMLParser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SRC, MEDIA, DIST = ROOT / "src", ROOT / "media", ROOT / "dist"
ORIGIN = "https://ontology.kimtoma.com"
REPO = "https://github.com/kimtoma/ontology"
STOPS = ("overview", "sources", "ontology", "graph", "playground", "review", "eval")
ATTRS = ("aria-label", "alt", "content", "data-copied")
# Korean that stays in the English page: what the visitor types into the Korean sample
KEEP = ("계약", "연체는 언제 되나요?", "한국어")
HANGUL = re.compile(r"[가-힣]")

GUIDE = {
    "ko": (
        f"{REPO}/blob/main/docs/GUIDE.ko.md",
        {
            "data": "6-내-데이터-넣기",
            "export": "내보내기",
            "agents": "다른-에이전트-연결하기",
            "accounts": "9-로그인과-계정",
        },
    ),
    "en": (
        f"{REPO}/blob/main/docs/GUIDE.md",
        {
            "data": "6-bring-your-own-data",
            "export": "exports",
            "agents": "connect-other-agents",
            "accounts": "9-sign-in-and-accounts",
        },
    ),
}


class Translator(HTMLParser):
    """Re-emits the document unchanged except for translated text nodes and attributes."""

    def __init__(self, table: dict[str, str]) -> None:
        super().__init__(convert_charrefs=False)
        self.table, self.out, self.raw, self.missing = table, [], 0, []

    def _attrs(self, tag_text: str) -> str:
        def swap(m: re.Match[str]) -> str:
            value = html.unescape(m.group(2))
            if value in self.table:
                return f'{m.group(1)}="{html.escape(self.table[value], quote=True)}"'
            if HANGUL.search(value):
                self.missing.append(value)
            return m.group(0)

        return re.sub(r'\b(%s)="([^"]*)"' % "|".join(ATTRS), swap, tag_text)

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "pre"):
            self.raw += 1
        self.out.append(self._attrs(self.get_starttag_text()))

    def handle_startendtag(self, tag, attrs):
        self.out.append(self._attrs(self.get_starttag_text()))

    def handle_endtag(self, tag):
        if tag in ("script", "style", "pre"):
            self.raw -= 1
        self.out.append(f"</{tag}>")

    def handle_data(self, data):
        text = data.strip()
        if self.raw or not text:
            self.out.append(data)
        elif text in self.table:
            self.out.append(data.replace(text, html.escape(self.table[text], quote=False)))
        else:
            if HANGUL.search(text):
                self.missing.append(text)
            self.out.append(data)

    def handle_entityref(self, name):
        self.out.append(f"&{name};")

    def handle_charref(self, name):
        self.out.append(f"&#{name};")

    def handle_comment(self, data):
        self.out.append(f"<!--{data}-->")

    def handle_decl(self, decl):
        self.out.append(f"<!{decl}>")


def translate(page: str, table: dict[str, str]) -> str:
    tr = Translator(table)
    tr.feed(page)
    tr.close()
    left = [m for m in tr.missing if not any(k in m for k in KEEP)]
    if left:
        sys.exit("no English for: " + " | ".join(sorted(set(left))))
    return "".join(tr.out)


def build_jsonld(lang: str) -> str:
    is_ko = lang == "ko"
    payload = {
        "@context": "https://schema.org",
        "@type": "SoftwareApplication",
        "name": "Ontology",
        "applicationCategory": "BusinessApplication",
        "operatingSystem": "macOS, Linux",
        "license": "https://opensource.org/licenses/MIT",
        "url": ORIGIN + ("/" if is_ko else "/en/"),
        "inLanguage": lang,
        "description": (
            "DB 표와 문서를 하나의 온톨로지로 엮습니다. 사람이 검토해 확정하고, 모든 답에는 출처가 붙으며, 정확도는 숫자로 확인합니다."
            if is_ko
            else "Tables and documents become one ontology. People confirm it, answers cite their sources, and accuracy is measured."
        ),
        "codeRepository": REPO,
        "softwareHelp": {
            "@type": "CreativeWork",
            "url": GUIDE[lang][0],
        },
        "offers": {
            "@type": "Offer",
            "price": "0",
            "priceCurrency": "USD",
        },
    }
    return json.dumps(payload, ensure_ascii=False)


def build_llms_txt() -> str:
    return f"""# Ontology

> Open-source (MIT) organizational knowledge platform that builds one evidence-backed ontology from databases, tables, and documents, with human review, measurable claim verification, and built-in enterprise governance.

- Website (Korean): {ORIGIN}/
- Website (English): {ORIGIN}/en/
- Source & Documentation: {REPO}
- User Guide (EN): {GUIDE["en"][0]}
- User Guide (KO): {GUIDE["ko"][0]}
- Web UI: {ORIGIN}/ui/
- MCP Discovery Manifest: {ORIGIN}/.well-known/mcp

## Built-in Enterprise Capabilities

- **Data Grades (`O/S/C/R`) & Korean PII Detection**: Public, Internal, Confidential, and Restricted tiers with automatic detection for resident IDs, financial accounts, phone numbers, email, names, and addresses. Unconfirmed sources stay Restricted (fail-closed).
- **Grade-Based Model Routing**: Routes builds, Workbench questions, definition drafts, claim checks, and evaluations above `ONTOLOGY_EXTERNAL_MAX_GRADE` strictly to an in-house model (Ollama or OpenAI-compatible). Refuses requests when no allowed model is configured.
- **HWP / HWPX (`kordoc`) & Korean OCR**: Reads Hancom HWP/HWPX/HWPML, PDF, DOCX, PPTX, Excel, CSV/Parquet/JSON/SQLite, and scanned images via built-in PP-OCRv5 Korean OCR while keeping verbatim sentence-level evidence.
- **Two-Person Publish Approval & Instant Restore**: New builds wait as candidate revisions until a second owner compares evaluation scores and publishes. Earlier published revisions can be restored immediately by moving the publish pointer.
- **SSO (OIDC / SAML 2.0), 4-Tier Roles & Air-Gapped Bundle**: Supports OIDC and SAML 2.0 sign-in, four roles (`viewer`, `reviewer`, `editor`, `owner`), per-user grade clearance, PostgreSQL scale-out workers, and offline Linux x86_64 install bundles.
- **MCP, Agent REST API & Remote `onto` CLI**: External agents (Claude Code, Cursor, Codex, scripts) read the ontology, verify claims, run read-only SPARQL, and submit verbatim-evidenced proposals that people confirm.

## Agent & MCP Surfaces

Bearer token (`Authorization: Bearer aok_...`, issued at `{ORIGIN}/ui/connect` or via `uv run onto agent tokens create <name>`) is required for `/mcp` and `/agent/v1/*`.

- Streamable HTTP MCP (JSON-RPC 2.0, protocol `2025-06-18`): `POST {ORIGIN}/mcp`
- Agent REST Base: `{ORIGIN}/agent/v1`
- OpenAPI Specification: `GET {ORIGIN}/agent/v1/openapi.json`
- Read Tools (`read` scope): `list_revisions`, `get_ontology_summary`, `search_concepts`, `get_concept`, `verify_claim`, `sparql_query`, `list_exports`
- Proposal Tools (`propose` scope): `propose_claim`, `report_conflict` (wait in human review inbox; never mutate the ontology directly)
- Exports: RDF/OWL, GraphML, Ossie, OKF (`GET {ORIGIN}/agent/v1/exports/{{rev}}.zip`)

## Quickstart (`--fast` 2-minute setup)

```bash
curl -fsSL https://raw.githubusercontent.com/kimtoma/ontology/main/scripts/bootstrap.sh \\
  | bash -s -- --yes --fast --provider claude
```

- Omit `--fast` for a full live build (~15 min), or pass `--provider codex`.
- Connect Claude Code via Streamable HTTP MCP:

```bash
claude mcp add --transport http ontology {ORIGIN}/mcp \\
  --header "Authorization: Bearer <aok_token>"
```

- Connect remotely via `onto` CLI:

```bash
onto login --server {ORIGIN}
```
"""


def build_mcp_manifest() -> str:
    manifest = {
        "name": "ontology",
        "title": "Ontology Knowledge Platform",
        "description": (
            "Evidence-backed organizational ontology built from tables and documents, "
            "with human review, claim verification, and grade-based governance."
        ),
        "homepage": f"{ORIGIN}/",
        "documentation": f"{ORIGIN}/llms.txt",
        "repository": REPO,
        "license": "MIT",
        "protocolVersion": "2025-06-18",
        "supportedProtocolVersions": ["2025-06-18", "2025-03-26", "2024-11-05"],
        "transport": {
            "type": "streamable-http",
            "endpoint": f"{ORIGIN}/mcp",
            "path": "/mcp",
            "method": "POST",
            "batchLimit": 20,
            "sse": False,
        },
        "rest": {
            "baseUrl": f"{ORIGIN}/agent/v1",
            "path": "/agent/v1",
            "openapi": f"{ORIGIN}/agent/v1/openapi.json",
            "openapiPath": "/agent/v1/openapi.json",
        },
        "authentication": {
            "type": "bearer",
            "header": "Authorization",
            "scheme": "Bearer",
            "tokenPrefix": "aok_",
            "scopes": ["read", "propose"],
            "tokenManagementUi": f"{ORIGIN}/ui/connect",
        },
        "capabilities": {
            "tools": {"listChanged": False},
            "readTools": [
                "list_revisions",
                "get_ontology_summary",
                "search_concepts",
                "get_concept",
                "verify_claim",
                "sparql_query",
                "list_exports",
            ],
            "proposeTools": ["propose_claim", "report_conflict"],
            "exports": ["rdf-owl", "graphml", "ossie", "okf"],
        },
    }
    return json.dumps(manifest, indent=2) + "\n"


def fill(page: str, lang: str, marks: dict) -> str:
    other = "en" if lang == "ko" else "ko"
    guide, anchors = GUIDE[lang]
    agent = (SRC / "prompts" / f"agent.{lang}.txt").read_text().strip()
    mcp = (SRC / "prompts" / f"mcp.{lang}.txt").read_text().strip()
    values = {
        "L": lang,
        "locale": "ko_KR" if lang == "ko" else "en_US",
        "otherL": other,
        "other": "/en/" if other == "en" else "/",
        "canonical": ORIGIN + ("/" if lang == "ko" else "/en/"),
        "guide": guide,
        "jsonld": build_jsonld(lang),
        "prompt.claude": html.escape(agent.replace("{{provider}}", "claude"), quote=False),
        "prompt.codex": html.escape(agent.replace("{{provider}}", "codex"), quote=False),
        "prompt.shell": html.escape(
            (SRC / "prompts" / "shell.txt").read_text().strip(), quote=False
        ),
        "prompt.mcp": html.escape(mcp, quote=False),
        **{f"a.{k}": v for k, v in anchors.items()},
        **{f"marks.{s}": ",".join(str(x) for x in marks[lang][s]) for s in STOPS},
    }
    page = re.sub(r"\{\{([A-Za-z.]+)\}\}", lambda m: values[m.group(1)], page)
    return page


def check_no_stray_hangul(en_html: str) -> None:
    cleaned = en_html
    for kept in KEEP:
        cleaned = cleaned.replace(kept, "")
    stray = sorted(set(re.findall(r"[가-힣][^<>\"'\n]*", cleaned)))
    if stray:
        sys.exit("untranslated Hangul in /en/: " + " | ".join(stray))


def main() -> None:
    template = (SRC / "index.html").read_text()
    table = json.loads((SRC / "en.json").read_text())
    marks = json.loads((MEDIA / "marks.json").read_text())
    if DIST.exists():
        shutil.rmtree(DIST)
    (DIST / "en").mkdir(parents=True)
    (DIST / ".well-known").mkdir(parents=True)
    shutil.copytree(MEDIA, DIST / "_site", ignore=shutil.ignore_patterns("marks.json", ".*"))
    ko_html = fill(template, "ko", marks)
    en_html = fill(translate(template, table), "en", marks)
    check_no_stray_hangul(en_html)
    (DIST / "index.html").write_text(ko_html)
    (DIST / "en" / "index.html").write_text(en_html)
    (DIST / "llms.txt").write_text(build_llms_txt())
    (DIST / ".well-known" / "mcp").write_text(build_mcp_manifest())
    missing = [
        m
        for m in re.findall(
            r'/_site/[^"\s]+',
            ko_html + en_html,
        )
        if not (DIST / m.lstrip("/")).exists()
    ]
    if missing:
        sys.exit("missing media: " + ", ".join(sorted(set(missing))))
    print(
        f"built {DIST} ({sum(f.stat().st_size for f in DIST.rglob('*') if f.is_file()) / 1e6:.1f} MB)"
    )


if __name__ == "__main__":
    main()
