# SPDX-License-Identifier: MIT
"""Properties for three bugs the first probes found (slug, _escape, free_port)."""

import re

import pytest
from hypothesis import example, given
from hypothesis import strategies as st
from markdown_it import MarkdownIt

from ontology import containers
from ontology.export import okf
from ontology.web.api import EXPORT_FILE_RE

_MD = MarkdownIt("commonmark")
#: characters that matter to Markdown block/inline syntax, mixed with ordinary text
_MD_CHARS = st.sampled_from(list("`~_-*+#>=|[]()<>!&\\.:1234567890 \tab가"))
md_text = st.one_of(st.text(_MD_CHARS, max_size=30), st.text(max_size=30))


# --- okf.slug ------------------------------------------------------------------------------


@given(st.text(max_size=200), st.sampled_from(["x", "concept", "doc"]))
@example("_-a", "x")
@example("__.x", "x")
@example("-_-_b", "x")
def test_slug_is_a_valid_export_segment(text, fallback):
    s = okf.slug(text, fallback)
    assert s == fallback or (EXPORT_FILE_RE.fullmatch(s) and s[0].isalnum())
    # the bundle files are "<slug>.md"
    assert EXPORT_FILE_RE.fullmatch(f"{s}.md")
    assert okf.slug(s, fallback) == s  # idempotent


def test_slug_found_counterexamples():
    assert okf.slug("_-a") == "a"
    assert okf.slug("__.x") == "x"


# --- okf._escape ---------------------------------------------------------------------------


def _assert_one_paragraph(tokens):
    types = [t.type for t in tokens]
    assert types in ([], ["paragraph_open", "inline", "paragraph_close"]), types
    for tok in tokens:
        for child in tok.children or []:
            assert not child.type.startswith("html"), child


@given(md_text)
@example("```")
@example("```python")
@example("~~~")
@example("~~~ info")
@example("_ _ _")
@example("___")
def test_escaped_text_is_one_plain_paragraph(text):
    _assert_one_paragraph(_MD.parse(okf._escape(text)))


@given(md_text)
@example("```js")
@example("--")  # "- --" is a thematic break (found by the thorough profile)
def test_escaped_text_stays_inside_its_list_item(text):
    types = [t.type for t in _MD.parse(f"- {okf._escape(text)}")]
    assert types[0] == "bullet_list_open" and types[-1] == "bullet_list_close"
    assert types.count("list_item_open") == 1
    assert not {"fence", "code_block", "hr", "html_block", "heading_open"} & set(types)


def test_escape_found_counterexamples():
    assert okf._escape("```python") == "\\```python"
    assert okf._escape("~~~") == "\\~~~"


# --- containers.free_port ------------------------------------------------------------------


@given(
    st.integers(min_value=1, max_value=70000),
    st.integers(min_value=1, max_value=300),
    st.sets(st.integers(min_value=1, max_value=70400), max_size=50),
    st.booleans(),
)
@example(65535, 100, {65535}, False)
def test_free_port_stays_in_the_tcp_range(start, limit, taken, all_taken):
    def listening(port):
        if port > 65535:  # what the real probe does: OverflowError, not OSError
            raise OverflowError("port must be 0-65535")
        return all_taken or port in taken

    hi = min(start + limit, 65536)
    expected = next((p for p in range(start, hi) if not listening(p)), None)
    if expected is None:
        with pytest.raises(containers.ContainerError):
            containers.free_port(start, limit=limit, listening=listening)
    else:
        assert containers.free_port(start, limit=limit, listening=listening) == expected
        assert start <= expected < hi


def test_free_port_found_counterexample():
    with pytest.raises(containers.ContainerError, match=re.escape("65535-65535")):
        containers.free_port(65535, listening=lambda p: p == 65535 or p > 65535 and 1 / 0)
