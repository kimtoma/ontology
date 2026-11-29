# SPDX-License-Identifier: MIT
"""Properties of small parsers and path builders: URL origins, Host headers, CLI API
paths, export markers, Word field codes and .doc streams, GFM tables."""

from __future__ import annotations

import time
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urlsplit

import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st
from markdown_it import MarkdownIt

from ontology import config
from ontology.cli_ops import INSTALLATION_PATHS, api_path
from ontology.engine import export_job
from ontology.unstructured import doc_word97, readers

# --- url_origin / key_origin_conflict / host_name -----------------------------------------

_URL = st.one_of(
    st.text(max_size=30),
    st.builds(
        lambda scheme, host, port, path: f"{scheme}://{host}{port}{path}",
        st.sampled_from(["http", "HTTPS", "https", "ftp", ""]),
        st.sampled_from(["localhost", "Example.COM", "127.0.0.1", "[::1]", "a:b@h", ""]),
        st.sampled_from(["", ":80", ":443", ":8080", ":0", ":99999", ":x"]),
        st.sampled_from(["", "/", "/v1", "?q=1", "#f"]),
    ),
)


def _oracle_origin(url: str) -> str:
    try:
        parts = urlsplit(url.strip())
        port = parts.port
    except ValueError:
        return ""
    scheme = parts.scheme.lower()
    if not scheme or not parts.hostname:
        return ""
    port = port or {"http": 80, "https": 443}.get(scheme)
    return f"{scheme}://{parts.hostname.lower()}:{port}"


@given(_URL)
@example("http://h:99999/")
@example("HTTP://Host/")
def test_url_origin_matches_urllib(url):
    assert config.url_origin(url) == _oracle_origin(url)


@given(st.text(max_size=8), _URL, _URL)
def test_key_origin_conflict(key, saved, new):
    conflict = config.key_origin_conflict(key, saved, new)
    assert conflict == (bool(key) and config.url_origin(saved) != config.url_origin(new))
    assert not config.key_origin_conflict(key, saved, saved)


_HOST = st.one_of(
    st.from_regex(r"[a-z0-9.-]{1,15}", fullmatch=True),
    st.from_regex(r"\[[0-9a-f:]{2,10}\]", fullmatch=True),
)


@given(_HOST, st.sampled_from(["", ":7800", ":80", ":"]), st.sampled_from(["", " ", "\t"]))
def test_host_name_strips_the_port_of_a_valid_host_header(host, port, pad):
    got = config.host_name(f"{pad}{host.upper()}{port}{pad}")
    assert got == host
    assert config.host_name(got) == got  # idempotent on what it returns for valid headers


def test_host_name_is_not_idempotent_on_invalid_headers():
    """Documented (docs/INVARIANTS.md): an unbracketed multi-colon Host header is not a
    valid Host; host_name drops only the last ``:part``."""
    assert config.host_name("a:b:c") == "a:b" and config.host_name("a:b") == "a"


# --- api_path ------------------------------------------------------------------------------

_PROJECT = st.one_of(
    st.text(min_size=1, max_size=12),
    st.sampled_from([".", "..", "a/b", "%2e", "?x", "#", "a b", "프로젝트"]),
)
_PATH = st.sampled_from(["/runs", "/runs/3", "/ontology/concepts?q=a/b", "/settings", "/status",
                         "/projects", "/providers/x", "/exports"])  # fmt: skip


def _segments(path: str) -> list[str]:
    """The path segments a URL client sends (dot segments resolved, RFC 3986 5.2.4)."""
    import httpx

    return httpx.URL("http://h" + path).raw_path.decode("ascii").split("/")[1:]


@given(_PATH, _PROJECT)
@example("/runs", "..")
@example("/runs", ".")
def test_api_path_puts_the_project_in_exactly_one_segment(path, project):
    url = api_path(path, project)
    assert url.startswith("/api/")
    if path.split("?", 1)[0].startswith(INSTALLATION_PATHS):
        assert url == "/api" + path
        return
    segs = _segments(url.split("?", 1)[0])
    assert segs[:2] == ["api", "projects"]
    assert unquote(segs[2]) == project
    assert "/".join(segs[3:]) == path.split("?", 1)[0].lstrip("/")


def test_api_path_with_no_project_is_the_default_alias():
    assert api_path("/runs", None) == "/api/runs"


# --- export marker file lists -------------------------------------------------------------

_REL = st.lists(st.sampled_from(["a", "b.txt", "..", ".", "", "okf", "x y", "/", "c\\d"]),
                min_size=1, max_size=4).map("/".join)  # fmt: skip


@given(st.one_of(st.none(), st.lists(st.one_of(_REL, st.integers()), max_size=5), st.text()))
def test_listed_files_are_clean_relative_paths(names):
    listed = export_job._listed_files({"files": names} if names is not None else {})
    if listed is None:
        return
    assert export_job.EXPORT_MARKER in listed
    for name in listed - {export_job.EXPORT_MARKER}:
        p = PurePosixPath(name)
        assert name and not p.is_absolute() and ".." not in p.parts and str(p) == name
        assert "." not in p.parts and "" not in name.split("/")  # no ./ nor // nor a trailing /


# --- Word field codes ----------------------------------------------------------------------

_FIELD_TEXT = st.text(st.sampled_from(["\x13", "\x14", "\x15", "a", "b", " "]), max_size=200)


@given(_FIELD_TEXT)
@example("\x13 HYPERLINK x \x14shown\x15 after")
@example("\x13" * 50 + "\x14" * 50 + "z" + "\x15" * 50)
def test_strip_fields_removes_every_field_mark(text):
    out = doc_word97._strip_fields(text)
    assert not set(out) & {"\x13", "\x14", "\x15"}
    assert len(out) <= len(text)
    plain = text.replace("\x13", "").replace("\x14", "").replace("\x15", "")
    if "\x13" not in text:
        assert out == plain  # without a field start nothing but stray marks goes
    it = iter(plain)
    assert all(ch in it for ch in out)  # kept characters keep their order


def test_strip_fields_is_linear():
    for text in ("\x13" * 200_000, "\x13\x14" * 100_000, "\x13" * 100_000 + "\x15" * 100_000):
        start = time.perf_counter()
        doc_word97._strip_fields(text)
        assert time.perf_counter() - start < 2.0


_FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "doc" / "field_code.doc"


def _streams() -> dict[str, bytes]:
    import olefile

    with olefile.OleFileIO(str(_FIXTURE)) as ole:
        return {n: ole.openstream(n).read() for n in ("WordDocument", "1Table", "0Table")
                if ole.exists(n)}  # fmt: skip


class _FakeOle:
    current: dict[str, bytes] = {}

    def __init__(self, _path):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def exists(self, name):
        return name in self.current

    def openstream(self, name):
        import io

        return io.BytesIO(self.current[name])


_MUTATION = st.lists(st.tuples(st.integers(0, 4096), st.integers(0, 255)), min_size=1, max_size=8)


@settings(max_examples=60)
@given(st.sampled_from(["WordDocument", "table"]), _MUTATION, st.integers(0, 6000))
def test_doc_reader_raises_only_read_error_on_corrupt_streams(which, flips, cut):
    import olefile

    streams = _streams()
    table = "1Table" if "1Table" in streams else "0Table"
    name = "WordDocument" if which == "WordDocument" else table
    data = bytearray(streams[name])
    for pos, byte in flips:
        if data:
            data[pos % len(data)] = byte
    streams[name] = bytes(data[: max(cut, 0)] if cut < len(data) else data)
    _FakeOle.current = streams
    real = (olefile.isOleFile, olefile.OleFileIO)
    olefile.isOleFile, olefile.OleFileIO = (lambda _p: True), _FakeOle
    try:
        try:
            text = doc_word97.extract_text(_FIXTURE)
        except readers.ReadError:
            return
        assert isinstance(text, str)
        assert len(text) <= max(len(s) for s in streams.values())
    finally:
        olefile.isOleFile, olefile.OleFileIO = real


@settings(max_examples=40)
@given(st.binary(max_size=2048), st.booleans())
def test_doc_reader_raises_only_read_error_on_random_files(data, ole_magic):
    import tempfile

    if ole_magic:
        data = bytes.fromhex("d0cf11e0a1b11ae1") + data
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "x.doc"
        path.write_bytes(data)
        with pytest.raises(readers.ReadError):
            doc_word97.extract_text(path)


# --- GFM tables ----------------------------------------------------------------------------

_MD_TABLE = MarkdownIt("commonmark").enable("table")
_CELL = st.text(
    st.sampled_from(list("ab |\\`*_<>-:\t\n")) | st.characters(blacklist_categories=("Cs",)),
    max_size=8,
)


@given(
    st.lists(_CELL, min_size=1, max_size=4),
    st.lists(st.lists(_CELL, max_size=6), max_size=6),
    st.integers(0, 5),
    st.integers(0, 3),
)
@example(["a"], [["x\\"], ["p\\|q"]], 5, 0)
def test_gfm_table_parses_back_to_its_shape(header, body, max_rows, more):
    text = readers.gfm_table([header, *body], max_rows=max_rows, more_columns=more)
    tokens = _MD_TABLE.parse(text)
    types = [t.type for t in tokens]
    assert types[0] == "table_open" and types.count("table_open") == 1
    width = len(header) + (1 if more else 0)
    rows = types.count("tr_open")
    # The closing "… N more rows" note follows a blank line, so it is not a table row
    # (formerly a documented counterexample, docs/INVARIANTS.md).
    assert rows == 1 + min(len(body), max_rows)
    if len(body) > max_rows:
        assert types[-1] == "paragraph_close" and "more rows" in text.rsplit("\n", 1)[-1]
    cells = types.count("th_open") + types.count("td_open")
    assert cells == width * rows
