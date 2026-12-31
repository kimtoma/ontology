# SPDX-License-Identifier: MIT
"""What the playground offers before the first question, and where a question goes.

* :func:`suggestions`: example questions, input hints and SPARQL examples written from the
  project's own snapshot (its most connected classes, its metrics, its tables), so a new
  project never shows another domain's examples. Deterministic: no model call.
* :func:`route`: the one input box of the playground decides between the three ways of
  asking (``chat``: grounded answer from the ontology; ``sql``: the NL-to-SQL agent over a
  structured source; ``sparql``: a query the user wrote). Rules only, so the choice is
  instant, explainable (``reason``) and the same every time; the user can always override it.
"""

from __future__ import annotations

import re
from typing import Any

from ontology.playground.sparql import EXAMPLES

LANGS = ("en", "ko")
#: Most examples of one kind the UI gets.
MAX_EXAMPLES = 4

_TEXT = {
    "en": {
        "chat.define": "How is {name} defined?",
        "chat.attributes": "What attributes does {name} have?",
        "chat.relation": "How are {a} and {b} related?",
        "chat.linked": "Which concepts are connected to {name}?",
        "chat.placeholder": "Ask about this ontology, e.g. {example}",
        "chat.placeholder.empty": "Ask about this ontology",
        "sql.count": "How many rows of {name} are there?",
        "sql.latest": "Show 5 rows of {name}",
        "sql.placeholder": "Ask about the data, e.g. {example}",
        "sql.unavailable": "This project has no built table source, so data questions are off.",
        "sparql.properties.title": "Properties of {name}",
        "sparql.properties.description": "Every property whose domain is {name}, with its range",
        "sparql.linked.title": "Classes linked to {name}",
        "sparql.linked.description": "Object properties going out of or into {name}",
        "sparql.metrics.title": "Metrics",
        "sparql.metrics.description": "Every metric class and its definition",
        "sparql.search.title": 'Labels containing "{word}"',
        "sparql.search.description": "Classes whose label or synonym contains the word",
    },
    "ko": {
        "chat.define": "{name}의 정의를 알려 주세요.",
        "chat.attributes": "{name}에는 어떤 속성이 있나요?",
        "chat.relation": "{a}, {b} 사이의 관계를 설명해 주세요.",
        "chat.linked": "{name}에 연결된 개념을 알려 주세요.",
        "chat.placeholder": "이 온톨로지에 물어보세요. 예: {example}",
        "chat.placeholder.empty": "이 온톨로지에 물어보세요",
        "sql.count": "{name} 데이터는 모두 몇 건인가요?",
        "sql.latest": "{name} 데이터 5건을 보여 주세요.",
        "sql.placeholder": "데이터에 물어보세요. 예: {example}",
        "sql.unavailable": "이 프로젝트에는 빌드된 표 소스가 없어 데이터 질문을 쓸 수 없습니다.",
        "sparql.properties.title": "{name}의 속성",
        "sparql.properties.description": "정의역이 {name}인 모든 속성과 그 치역",
        "sparql.linked.title": "{name}에 연결된 클래스",
        "sparql.linked.description": "{name}에서 나가거나 {name}으로 들어오는 객체 속성",
        "sparql.metrics.title": "지표 목록",
        "sparql.metrics.description": "모든 지표 클래스와 정의",
        "sparql.search.title": '이름에 "{word}"가 들어간 클래스',
        "sparql.search.description": "이름이나 동의어에 이 단어가 들어간 클래스",
    },
}


def _lang(lang: str | None) -> str:
    return lang if lang in LANGS else "en"


#: The built-in examples (:data:`~ontology.playground.sparql.EXAMPLES`) in Korean, by id:
#: (title, description). The query text is never translated.
_BUILTIN_KO: dict[str, tuple[str, str]] = {
    "classes": ("클래스 목록", "모든 owl:Class와 그 출처(정형 용어 / 문서 개념)"),
    "term-synonyms": ("용어별 동의어", "정형 용어와 그 동의어(문서에서 정렬된 이름 포함)"),
    "aligned-concepts": ("정렬된 개념", "정렬로 용어에 연결된 문서 개념(하위/관련)과 신뢰도"),
    "relation-evidence": ("관계와 근거", "문서에서 추출한 관계와 그 인용문, 문서, 쪽"),
    "business-rules": ("업무 규칙", "업무 규칙(onto:BusinessRule) 개체와 설명"),
    "concepts-per-document": (
        "문서별 개념",
        "근거(prov:wasDerivedFrom)로 연결된 클래스와 개체를 문서별로",
    ),
    "property-domain-range": ("속성의 정의역과 치역", "객체 속성과 데이터 속성의 정의역과 치역"),
    "unaligned-concepts": (
        "정렬되지 않은 개념",
        "어떤 정형 용어에도 연결되지 않은 문서 개념 클래스",
    ),
}


def builtin_examples(lang: str | None = None) -> list[dict[str, str]]:
    """The built-in SPARQL examples with title and description in *lang* (copies)."""
    out = [dict(example) for example in EXAMPLES]
    if _lang(lang) == "ko":
        for example in out:
            title, description = _BUILTIN_KO.get(example["id"], (None, None))
            if title and description:
                example["title"], example["description"] = title, description
    return out


def _literal_ok(label: str) -> bool:
    """Whether *label* can sit inside a double-quoted SPARQL string as written."""
    return bool(label) and not re.search(r'["\\\n\r]', label) and len(label) <= 80


def _ranked(model: Any) -> tuple[list[Any], dict[str, int], list[tuple[Any, Any]]]:
    """Classes by how connected they are (most first, then by label), each class's degree,
    and the class pairs an object property links (most connected pairs first)."""
    degree: dict[str, int] = dict.fromkeys(model.classes, 0)
    pairs: dict[tuple[str, str], int] = {}
    for p in model.properties.values():
        if p.source == "vocabulary":
            continue
        ends = {e for e in (p.subject_node or p.domain, p.object_node or p.range) if e in degree}
        for end in ends:
            degree[end] += 1
        a, b = p.subject_node or p.domain, p.object_node or p.range
        if p.kind == "object" and a in degree and b in degree and a != b:
            pairs[(a, b)] = pairs.get((a, b), 0) + 1
    classes = sorted(model.classes.values(), key=lambda c: (-degree[c.local], c.label))
    linked = sorted(pairs, key=lambda k: (-(degree[k[0]] + degree[k[1]]), k))
    return classes, degree, [(model.classes[a], model.classes[b]) for a, b in linked]


def _is_metric(cls: Any) -> bool:
    return "Metric" in (cls.extra_types or []) or cls.kind == "metric"


_QUALIFIED = re.compile(r"^(.*\S)\s*\(([A-Za-z_][A-Za-z0-9_]*\.[A-Za-z_][A-Za-z0-9_.]*)\)\s*$")


def display_name(label: str) -> str:
    """The name a Term is shown by. The engine keeps Term names unique across the whole
    installation by appending the table to a name another project or source already uses
    (``Contract (ontology_src_guide__quick.public.contracts)``); that qualifier, which
    names an internal database, is left out of everything a person reads. A query keeps
    the stored label. An ordinary parenthesis (``Annual Recurring Revenue (ARR)``) stays."""
    match = _QUALIFIED.match(label)
    return match.group(1) if match else label


def _is_attribute(cls: Any) -> bool:
    return cls.kind == "attribute"


def _unique(items: list[str]) -> list[str]:
    seen: set[str] = set()
    return [x for x in items if x and not (x in seen or seen.add(x))][:MAX_EXAMPLES]


def sparql_examples(model: Any, lang: str | None = None) -> list[dict[str, str]]:
    """SPARQL examples about *model*'s own classes, then the general ones that apply to it
    (the Term and alignment examples need a structured source)."""
    text = _TEXT[_lang(lang)]
    classes, degree, _ = _ranked(model)
    out: list[dict[str, str]] = []
    hub = next(
        (c for c in classes if degree[c.local] and not _is_attribute(c) and _literal_ok(c.label)),
        None,
    )
    if hub is not None:
        name = hub.label  # in the query: the stored label
        shown = display_name(name)
        out.append(
            {
                "id": "project-properties",
                "title": text["sparql.properties.title"].format(name=shown),
                "description": text["sparql.properties.description"].format(name=shown),
                "query": f"""SELECT ?property ?label ?range WHERE {{
  ?class rdfs:label ?name .
  FILTER(STR(?name) = "{name}")
  ?property rdfs:domain ?class ;
            rdfs:label ?label .
  OPTIONAL {{ ?property rdfs:range ?range }}
}}
ORDER BY ?label""",
            }
        )
        out.append(
            {
                "id": "project-linked",
                "title": text["sparql.linked.title"].format(name=shown),
                "description": text["sparql.linked.description"].format(name=shown),
                "query": f"""SELECT DISTINCT ?relation ?other WHERE {{
  ?class rdfs:label ?name .
  FILTER(STR(?name) = "{name}")
  ?p a owl:ObjectProperty ;
     rdfs:label ?relation .
  {{ ?p rdfs:domain ?class ; rdfs:range ?o }}
  UNION
  {{ ?p rdfs:range ?class ; rdfs:domain ?o }}
  ?o rdfs:label ?other .
}}
ORDER BY ?other""",
            }
        )
        word = next((w for w in re.split(r"[\s_\-·]+", shown) if len(w) >= 2), "")
        if word and _literal_ok(word) and word != shown:
            out.append(
                {
                    "id": "project-search",
                    "title": text["sparql.search.title"].format(word=word),
                    "description": text["sparql.search.description"],
                    "query": f"""SELECT DISTINCT ?class ?label WHERE {{
  ?class a owl:Class ;
         rdfs:label ?label .
  OPTIONAL {{ ?class skos:altLabel ?alt }}
  FILTER(CONTAINS(LCASE(STR(?label)), "{word.lower()}")
         || CONTAINS(LCASE(COALESCE(STR(?alt), "")), "{word.lower()}"))
}}
ORDER BY ?label""",
                }
            )
    if any(_is_metric(c) for c in classes):
        out.append(
            {
                "id": "project-metrics",
                "title": text["sparql.metrics.title"],
                "description": text["sparql.metrics.description"],
                "query": """SELECT ?metric ?label ?definition WHERE {
  ?metric a onto:Metric ;
          rdfs:label ?label .
  OPTIONAL { ?metric skos:definition ?definition }
}
ORDER BY ?label""",
            }
        )
    has_structured = any(c.source == "structured" for c in classes)
    for example in builtin_examples(lang):
        needs_structured = '"structured"' in example["query"] or '"alignment"' in example["query"]
        if has_structured or not needs_structured:
            out.append(example)
    return out


def suggestions(model: Any, structured: list[str], lang: str | None = None) -> dict[str, Any]:
    """Examples and hints for the playground of *model* (*structured*: the names of the
    project's built structured sources, the targets of data questions)."""
    lang = _lang(lang)
    text = _TEXT[lang]
    classes, degree, linked = _ranked(model)
    entities = [c for c in classes if not _is_attribute(c) and not _is_metric(c)]
    metrics = sorted((c for c in classes if _is_metric(c)), key=lambda c: c.label)
    hubs = [c for c in entities if degree[c.local]] or entities
    chat: list[str] = []
    if metrics:
        chat.append(text["chat.define"].format(name=display_name(metrics[0].label)))
    if hubs:
        chat.append(text["chat.attributes"].format(name=display_name(hubs[0].label)))
    pair = next(((a, b) for a, b in linked if not _is_attribute(a) and not _is_attribute(b)), None)
    if pair:
        chat.append(
            text["chat.relation"].format(
                a=display_name(pair[0].label), b=display_name(pair[1].label)
            )
        )
    if len(hubs) > 1:
        chat.append(text["chat.linked"].format(name=display_name(hubs[1].label)))
    if not chat and classes:
        chat.append(text["chat.define"].format(name=display_name(classes[0].label)))
    chat = _unique(chat)
    tables = [c for c in classes if c.source == "structured" and c.tables]
    sql: list[str] = []
    if structured:
        for cls in tables[:2]:
            sql.append(text["sql.count"].format(name=display_name(cls.label)))
        if tables:
            sql.append(text["sql.latest"].format(name=display_name(tables[0].label)))
    sql = _unique(sql)
    return {
        "lang": lang,
        "chat": {
            "examples": chat,
            "placeholder": text["chat.placeholder"].format(example=chat[0])
            if chat
            else text["chat.placeholder.empty"],
        },
        "sql": {
            "available": bool(structured),
            "sources": list(structured),
            "examples": sql,
            "placeholder": text["sql.placeholder"].format(example=sql[0])
            if sql
            else (text["sql.unavailable"] if not structured else ""),
        },
        "sparql": {"examples": sparql_examples(model, lang)},
        # where the playground's graph panel starts before anything is picked: the most
        # connected class of the project
        "graph": {"center": hubs[0].local if hubs else (classes[0].local if classes else None)},
    }


# --- routing ----------------------------------------------------------------------------

_SPARQL_START = re.compile(
    r"^\s*(?:#[^\n]*\n\s*)*(?:PREFIX\s+[\w-]*:|BASE\s*<|ASK\b|CONSTRUCT\b|DESCRIBE\b|SELECT\b)",
    re.IGNORECASE,
)
_SPARQL_BODY = re.compile(r"\{[^{}]*\?\w+|<[^<>\s]+>|\b\w*:\w+\s", re.IGNORECASE)
_SQL_START = re.compile(r"^\s*(?:SELECT|WITH)\b[\s\S]*\bFROM\b", re.IGNORECASE)
#: Words of a question about rows and numbers (counts, sums, rankings, periods).
_DATA_WORDS = re.compile(
    r"몇\s*(?:건|명|개|번|곳|회)|건수|개수|인원\s*수|합계|총합|총액|평균|최대|최소|최댓값|최솟값"
    r"|상위\s*\d|하위\s*\d|가장\s*(?:큰|작은|많은|적은|높은|낮은|최근|오래)"
    r"|순위|집계|통계|추이|월별|일별|주별|연도별|분기별|\d+\s*(?:건|개|명|행)\s*(?:만|을|를)?\s*(?:보여|조회|뽑|나열)"
    r"|목록을?\s*(?:보여|조회|뽑)|데이터를?\s*(?:보여|조회|뽑)"
    r"|\bhow many\b|\bcount\b|\bnumber of\b|\btotal\b|\bsum\b|\baverage\b|\bavg\b|\bmean\b"
    r"|\btop\s+\d+|\bhighest\b|\blowest\b|\blargest\b|\bsmallest\b|\bmost recent\b"
    r"|\bper (?:month|day|week|year|quarter)\b|\bmonthly\b|\bshow \d+\b|\blist (?:all|the|\d+)\b",
    re.IGNORECASE,
)

MODES = ("chat", "sql", "sparql")


def looks_like_sparql(text: str) -> bool:
    """Whether *text* is a SPARQL query the user wrote (not a question about SPARQL)."""
    if not _SPARQL_START.match(text) or "{" not in text:
        return False
    return bool(_SPARQL_BODY.search(text))


def route(text: str, *, has_structured: bool) -> dict[str, Any]:
    """``{"mode", "reason"}`` for one playground input.

    ``sparql`` for a SPARQL query; ``sql`` for a question about rows and numbers when the
    project has a built structured source; else ``chat``. ``reason`` is a stable code the UI
    words (``sparql_query``, ``data_question``, ``sql_text``, ``no_structured_source``,
    ``ontology_question``)."""
    if looks_like_sparql(text):
        return {"mode": "sparql", "reason": "sparql_query"}
    sql_text = bool(_SQL_START.match(text))
    if sql_text or _DATA_WORDS.search(text):
        if has_structured:
            return {"mode": "sql", "reason": "sql_text" if sql_text else "data_question"}
        return {"mode": "chat", "reason": "no_structured_source"}
    return {"mode": "chat", "reason": "ontology_question"}
