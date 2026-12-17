# SPDX-License-Identifier: MIT
"""Build the public product page: `python3 site/build.py` writes site/dist/.

One Korean template (src/index.html) and one dictionary (src/en.json) give two static pages:
`/` (Korean) and `/en/` (English). Media (screen recordings per language) is copied to
`/_site/`. Text is translated at build time by exact match of a text node or of an
aria-label/alt/content attribute; a Korean string left in the English page fails the build
unless it is listed in KEEP (sample data that really is Korean).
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


def fill(page: str, lang: str, marks: dict) -> str:
    other = "en" if lang == "ko" else "ko"
    guide, anchors = GUIDE[lang]
    agent = (SRC / "prompts" / f"agent.{lang}.txt").read_text().strip()
    values = {
        "L": lang,
        "locale": "ko_KR" if lang == "ko" else "en_US",
        "otherL": other,
        "other": "/en/" if other == "en" else "/",
        "canonical": ORIGIN + ("/" if lang == "ko" else "/en/"),
        "guide": guide,
        "prompt.claude": html.escape(agent.replace("{{provider}}", "claude"), quote=False),
        "prompt.codex": html.escape(agent.replace("{{provider}}", "codex"), quote=False),
        "prompt.shell": html.escape(
            (SRC / "prompts" / "shell.txt").read_text().strip(), quote=False
        ),
        **{f"a.{k}": v for k, v in anchors.items()},
        **{f"marks.{s}": ",".join(str(x) for x in marks[lang][s]) for s in STOPS},
    }
    page = re.sub(r"\{\{([A-Za-z.]+)\}\}", lambda m: values[m.group(1)], page)
    return page


def main() -> None:
    template = (SRC / "index.html").read_text()
    table = json.loads((SRC / "en.json").read_text())
    marks = json.loads((MEDIA / "marks.json").read_text())
    if DIST.exists():
        shutil.rmtree(DIST)
    (DIST / "en").mkdir(parents=True)
    shutil.copytree(MEDIA, DIST / "_site", ignore=shutil.ignore_patterns("marks.json", ".*"))
    (DIST / "index.html").write_text(fill(template, "ko", marks))
    (DIST / "en" / "index.html").write_text(fill(translate(template, table), "en", marks))
    missing = [
        m
        for m in re.findall(
            r'/_site/[^"\s]+',
            (DIST / "index.html").read_text() + (DIST / "en" / "index.html").read_text(),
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
