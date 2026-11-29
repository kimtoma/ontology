# SPDX-License-Identifier: MIT
"""Secrets never leak through the maskers, and the .env editor round-trips values
(invariant 8: the file it writes is private, its backups are private and scrubbed, and a
failed write leaves the old file in place)."""

from __future__ import annotations

import io
import os
import stat
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from dotenv import dotenv_values
from hypothesis import assume, example, given
from hypothesis import strategies as st

from ontology import onboarding
from ontology.onboarding import EnvFile, scrub_secrets
from ontology.web.api import mask
from ontology.web.providers.base import scrub
from ontology.web.providers.passthrough import REDACTED, PassthroughProvider

_SECRET = st.text(st.sampled_from("abcdefXYZ0123456789"), min_size=8, max_size=24)
_FILLER = st.text(st.sampled_from("abc XYZ.,:;=\"'\n-_/@"), max_size=20)


# --- scrub_secrets (.env backups) ----------------------------------------------------------

_KEYS = st.sampled_from(["OPENAI_API_KEY", "POSTGRES_PASSWORD", "MY_TOKEN", "client_secret",
                         "ONTOLOGY_PORT", "PATH"])  # fmt: skip
_PREFIX = st.sampled_from(["", "export ", "# ", "#export ", "  "])


@given(st.lists(st.tuples(_PREFIX, _KEYS, st.sampled_from(["=", " = "]), _SECRET), max_size=6))
def test_scrub_secrets_hides_every_secret_value_and_keeps_other_lines(lines):
    text = "".join(f"{p}{k}{eq}{v}\n" for p, k, eq, v in lines)
    out = scrub_secrets(text)
    assert len(out.splitlines()) == len(text.splitlines())
    for (p, k, eq, v), line in zip(lines, out.splitlines(), strict=True):
        if onboarding.SECRET_KEY_RE.search(k):
            assert v not in line and line == f"{p}{k}{eq}***"
        else:
            assert line == f"{p}{k}{eq}{v}"
    assert scrub_secrets(out) == out


@given(_KEYS, _SECRET, st.sampled_from(["\u2028", "\x1e", "\x0c", "\x85", "\x0b"]))
def test_scrub_secrets_hides_values_with_unicode_line_separators(key, secret, sep):
    """Found counterexample: str.splitlines broke ``KEY="ab<U+2028>cd"`` in two and only
    the first part was scrubbed."""
    out = scrub_secrets(f'{key}="{secret[:4]}{sep}{secret[4:]}"\n')
    if onboarding.SECRET_KEY_RE.search(key):
        assert secret[4:] not in out and out == f"{key}=***\n"


@given(st.text(max_size=80))
def test_scrub_secrets_only_touches_assignment_values(text):
    out = scrub_secrets(text)
    assert len(out.splitlines()) == len(text.splitlines())
    assert scrub_secrets(out) == out


# --- EnvFile set / get / unset -------------------------------------------------------------

_VALUE = st.text(
    st.characters(blacklist_categories=("Cs",), blacklist_characters="\r\n\x00"), max_size=20
)
_ENV_KEY = st.from_regex(r"[A-Z_][A-Z0-9_]{0,8}", fullmatch=True)
_OTHER_LINES = st.lists(
    st.sampled_from(["# comment", "", "OTHER=1", "export X_Y='a b'", "# K=old", "  ", "Z = 2"]),
    max_size=5,
)


@given(_ENV_KEY, _VALUE, _OTHER_LINES)
@example("K", "${HOME}", [])
@example("K", "a${X}b", [])
@example("A", "\x1e", ["A=1"])
@example("A", "x\u2028y", ["# A=old"])
def test_env_set_get_round_trip_through_dotenv(key, value, other):
    assume(key not in {"OTHER", "X_Y", "Z"})
    original = "".join(f"{line}\n" for line in other)
    env = EnvFile(original, existed=True)
    try:
        env.set(key, value)
    except ValueError:
        assert "${" in value  # the only refused single-line value (see below)
        assert env.render() == original
        return
    parsed = dotenv_values(stream=io.StringIO(env.render()))
    assert parsed.get(key) == value and env.get(key) == value
    # every line that is not the key's own stays byte-identical
    # the key's active lines are replaced, else its first commented ``# KEY=`` line
    before = [line for line in original.split("\n")[:-1] if not line.startswith(f"{key}=")]
    if len(before) == len(original.split("\n")[:-1]):
        first = next((i for i, x in enumerate(before) if x.startswith(f"# {key}=")), None)
        if first is not None:
            del before[first]
    kept = [line for line in env.render().split("\n") if not line.startswith(f"{key}=")]
    assert kept[: len(before)] == before
    assert all(not line.strip() or line == onboarding.INIT_BLOCK for line in kept[len(before) :])
    # a second edit of the same key keeps the file well-formed
    env2 = EnvFile(env.render(), existed=True)
    env2.set(key, "second")
    assert (
        env2.get(key) == "second"
        and sum(line.startswith(f"{key}=") for line in env2.render().split("\n")) == 1
    )
    env.unset(key)
    assert env.get(key) is None


@given(_ENV_KEY, st.sampled_from(["a\nb", "x\r", "\n"]))
def test_env_set_refuses_multi_line_values(key, value):
    env = EnvFile("A=1\n")
    with pytest.raises(ValueError):
        env.set(key, value)
    assert env.render() == "A=1\n"


def test_env_set_refuses_interpolation_it_cannot_store():
    """Found counterexample: python-dotenv expands ``${NAME}`` in every value (quoted or
    not, no escape exists), so ``K="${HOME}"`` read back as the home directory."""
    env = EnvFile("")
    with pytest.raises(ValueError, match=r"\$\{"):
        env.set("ONTOLOGY_OPENAI_API_KEY", "abc${HOME}def")
    assert env.render() == ""


# --- invariant 8: EnvFile.write -------------------------------------------------------------


@given(
    st.dictionaries(_ENV_KEY, _SECRET, min_size=1, max_size=4),
    st.sampled_from([0o600, 0o644, 0o640, 0o400, 0o777]),
    st.booleans(),
)
def test_env_write_is_private_scrubbed_and_atomic(values, mode, fail_replace):
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / ".env"
        old = "".join(f"POSTGRES_PASSWORD=old-secret-{i}\n" for i in range(2))
        path.write_text(old, encoding="utf-8")
        os.chmod(path, mode)
        env = EnvFile.load(path)
        for k, v in values.items():
            env.set(k, v)
        if fail_replace:
            real = os.replace

            def broken(src, dst):
                raise OSError("disk full")

            os.replace = broken
            try:
                with pytest.raises(OSError):
                    env.write()
            finally:
                os.replace = real
            # the old file is untouched and no temp file is left behind
            assert path.read_text(encoding="utf-8") == old
            assert not [p for p in Path(tmp).iterdir() if ".tmp-" in p.name]
        else:
            backup = env.write()
            assert path.read_text(encoding="utf-8") == env.render()
            assert stat.S_IMODE(path.stat().st_mode) & ~0o600 == 0
            assert backup is not None
            assert stat.S_IMODE(backup.stat().st_mode) == 0o600
            assert "old-secret" not in backup.read_text(encoding="utf-8")
            assert stat.S_IMODE(path.stat().st_mode) == mode & 0o600


# --- redact / mask / scrub ------------------------------------------------------------------


@given(_SECRET, _FILLER, _FILLER, st.integers(0, 16))
def test_passthrough_redact_hides_the_secret_and_its_long_prefixes(secret, a, b, cut):
    provider = SimpleNamespace(secrets=lambda: [secret])
    partial = secret[: max(8, len(secret) - cut)]
    for text in (f"{a}{secret}{b}", f"{a}{partial}***{b}"):
        out = PassthroughProvider.redact(provider, text)  # type: ignore[arg-type]
        assert secret not in out and partial not in out
        assert REDACTED in out


_SECRET_NAMES = st.sampled_from(["password", "POSTGRES_PASSWORD", "api_key", "OPENAI_API_KEY",
                                 "client_secret", "token", "PRIVATE_KEY", "passwd"])  # fmt: skip
_SEP = st.sampled_from(["=", ": ", " = ", '": "', "':'"])


@given(_SECRET_NAMES, _SEP, _SECRET, _FILLER)
def test_mask_hides_key_value_secrets_and_is_idempotent(name, sep, secret, tail):
    text = f"{name}{sep}{secret} {tail}"
    out = mask(text)
    assert secret not in out
    assert mask(out) == out


@given(_SECRET, _FILLER)
def test_mask_hides_url_passwords_bearer_tokens_and_api_keys(secret, tail):
    for text in (
        f"postgresql://user:{secret}@host/db {tail}",
        f"Authorization: Bearer {secret} {tail}",
        f"key sk-{secret} {tail}",
        f"nvapi-{secret}",
    ):
        out = mask(text)
        assert secret not in out and mask(out) == out


@given(
    st.recursive(
        st.text(max_size=6),
        lambda i: st.dictionaries(st.text(max_size=8), i, max_size=3) | st.lists(i, max_size=3),
        max_leaves=6,
    )
)  # noqa: E501
def test_mask_is_total_and_idempotent_on_json_values(value):
    assert mask(mask(value)) == mask(value)


@given(
    st.from_regex(r"[a-z0-9._%+-]{1,10}@[a-z0-9-]{1,8}\.[a-z]{2,4}", fullmatch=True),
    _FILLER,
    st.integers(10, 400),
)
@example("a@b.co", "", 10)
def test_scrub_hides_emails_and_respects_the_limit(email, filler, limit):
    out = scrub(f"{filler} user {email} failed {filler}", limit)
    assert email not in out and len(out) <= limit
