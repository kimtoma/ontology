# SPDX-License-Identifier: MIT
"""Single sign-on with SAML 2.0: the test is the IdP. A key and a self-signed certificate
are generated, the IdP metadata is written to a file, responses are built with lxml and
signed with ``signxml``. Every refusal must leave no session and one ``login_failed`` row."""

from __future__ import annotations

import base64
import copy
import hashlib
import logging
import re
import secrets
import zlib
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.x509.oid import NameOID
from fastapi.testclient import TestClient
from lxml import etree
from signxml import XMLSigner, methods
from signxml.algorithms import CanonicalizationMethod, DigestAlgorithm, SignatureMethod

from ontology.config import Settings
from ontology.store import accounts as acc
from ontology.store.accounts import Accounts
from ontology.store.db import Store
from ontology.web import app as web
from ontology.web import auth as auth_mod
from ontology.web import saml as saml_mod
from ontology.web.runs import RunManager

PUBLIC = "https://onto.example.com"
ACS = f"{PUBLIC}/api/auth/sso/acs"
SP_ENTITY = f"{PUBLIC}/api/auth/sso/metadata"
IDP_ENTITY = "https://idp.example.com/entity"
IDP_SSO = "https://idp.example.com/sso"
LOGIN_ERROR = "/ui/login?error=sso"
SESSION = "__Host-onto_session"
SAMLP = "urn:oasis:names:tc:SAML:2.0:protocol"
SAML = "urn:oasis:names:tc:SAML:2.0:assertion"
DS = "http://www.w3.org/2000/09/xmldsig#"
EXC_C14N = "http://www.w3.org/2001/10/xml-exc-c14n#"
CROSS_SITE = {"Origin": "https://idp.example", "Sec-Fetch-Site": "cross-site"}


def _cert(key, cn="idp.example.com", days=365):
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])
    now = datetime.now(UTC)
    builder = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=abs(days) + 1))
        .not_valid_after(now + timedelta(days=days))
    )
    return builder.sign(key, hashes.SHA256())


def _pem(cert) -> str:
    return cert.public_bytes(serialization.Encoding.PEM).decode()


def _key_pem(key) -> bytes:
    return key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )


KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
CERT = _cert(KEY)
KEY2 = rsa.generate_private_key(public_exponent=65537, key_size=2048)
CERT2 = _cert(KEY2)
OTHER_KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
OTHER_CERT = _cert(OTHER_KEY)
EC_KEY = ec.generate_private_key(ec.SECP256R1())
EC_CERT = _cert(EC_KEY)


def _b64cert(cert) -> str:
    return base64.b64encode(cert.public_bytes(serialization.Encoding.DER)).decode()


def metadata_xml(certs=(CERT,), *, entity=IDP_ENTITY, sso=IDP_SSO, binding=None) -> str:
    keys = "".join(
        f'<md:KeyDescriptor use="signing"><ds:KeyInfo xmlns:ds="{DS}"><ds:X509Data>'
        f"<ds:X509Certificate>{_b64cert(c)}</ds:X509Certificate></ds:X509Data></ds:KeyInfo>"
        "</md:KeyDescriptor>"
        for c in certs
    )
    binding = binding or "urn:oasis:names:tc:SAML:2.0:bindings:HTTP-Redirect"
    return (
        '<md:EntityDescriptor xmlns:md="urn:oasis:names:tc:SAML:2.0:metadata" '
        f'entityID="{entity}"><md:IDPSSODescriptor '
        'protocolSupportEnumeration="urn:oasis:names:tc:SAML:2.0:protocol">'
        f'{keys}<md:SingleSignOnService Binding="{binding}" Location="{sso}"/>'
        "</md:IDPSSODescriptor></md:EntityDescriptor>"
    )


def _ts(delta_s: float) -> str:
    return (datetime.now(UTC) + timedelta(seconds=delta_s)).strftime("%Y-%m-%dT%H:%M:%SZ")


class Spec:
    """The knobs of one assertion/response; the defaults are a valid one."""

    def __init__(self, request_id, **kw):
        self.request_id = request_id
        self.issuer = IDP_ENTITY
        self.audience = SP_ENTITY
        self.recipient = ACS
        self.destination = ACS
        self.in_response_to = request_id
        self.subject_irt = request_id
        self.name_id = "kim@example.com"
        self.name_id_xml = None
        self.name_format = "urn:oasis:names:tc:SAML:1.1:nameid-format:emailAddress"
        self.not_before = -10
        self.not_on_or_after = 300
        self.status = "urn:oasis:names:tc:SAML:2.0:status:Success"
        self.attributes = ""
        self.assertion_id = "_a" + secrets.token_hex(8)
        self.response_id = "_r" + secrets.token_hex(8)
        self.extra_conditions = ""
        self.encrypted = False
        for k, v in kw.items():
            if not hasattr(self, k):
                raise AttributeError(k)
            setattr(self, k, v)


def assertion_xml(s: Spec) -> str:
    irt = f' InResponseTo="{s.subject_irt}"' if s.subject_irt else ""
    name_id = s.name_id_xml or s.name_id
    return (
        f'<saml:Assertion xmlns:saml="{SAML}" ID="{s.assertion_id}" Version="2.0" '
        f'IssueInstant="{_ts(0)}"><saml:Issuer>{s.issuer}</saml:Issuer>'
        f'<ds:Signature xmlns:ds="{DS}" Id="placeholder"/>'
        f'<saml:Subject><saml:NameID Format="{s.name_format}">{name_id}</saml:NameID>'
        '<saml:SubjectConfirmation Method="urn:oasis:names:tc:SAML:2.0:cm:bearer">'
        f'<saml:SubjectConfirmationData Recipient="{s.recipient}"{irt} '
        f'NotOnOrAfter="{_ts(s.not_on_or_after)}"/></saml:SubjectConfirmation></saml:Subject>'
        f'<saml:Conditions NotBefore="{_ts(s.not_before)}" '
        f'NotOnOrAfter="{_ts(s.not_on_or_after)}"><saml:AudienceRestriction>'
        f"<saml:Audience>{s.audience}</saml:Audience></saml:AudienceRestriction>"
        f"{s.extra_conditions}</saml:Conditions>"
        f'<saml:AuthnStatement AuthnInstant="{_ts(-5)}"><saml:AuthnContext>'
        "<saml:AuthnContextClassRef>urn:oasis:names:tc:SAML:2.0:ac:classes:Password"
        "</saml:AuthnContextClassRef></saml:AuthnContext></saml:AuthnStatement>"
        f"{s.attributes}</saml:Assertion>"
    )


def response_xml(s: Spec, assertion: str | None = None) -> str:
    irt = f' InResponseTo="{s.in_response_to}"' if s.in_response_to else ""
    dest = f' Destination="{s.destination}"' if s.destination else ""
    body = assertion if assertion is not None else assertion_xml(s)
    if s.encrypted:
        body = f'<saml:EncryptedAssertion xmlns:saml="{SAML}"><x/></saml:EncryptedAssertion>'
    return (
        f'<samlp:Response xmlns:samlp="{SAMLP}" xmlns:saml="{SAML}" ID="{s.response_id}" '
        f'Version="2.0" IssueInstant="{_ts(0)}"{dest}{irt}>'
        f"<saml:Issuer>{s.issuer}</saml:Issuer>"
        f'<ds:Signature xmlns:ds="{DS}" Id="placeholder"/>'
        f'<samlp:Status><samlp:StatusCode Value="{s.status}"/></samlp:Status>{body}'
        "</samlp:Response>"
    )


def sign(
    element,
    key=KEY,
    cert=CERT,
    *,
    alg=SignatureMethod.RSA_SHA256,
    digest=DigestAlgorithm.SHA256,
    c14n=CanonicalizationMethod.EXCLUSIVE_XML_CANONICALIZATION_1_0,
    embed=True,
):
    signer = XMLSigner(
        method=methods.enveloped,
        signature_algorithm=alg,
        digest_algorithm=digest,
        c14n_algorithm=c14n,
    )
    return signer.sign(
        element,
        key=_key_pem(key),
        cert=_pem(cert) if embed else None,
        reference_uri=f"#{element.get('ID')}",
        id_attribute="ID",
    )


def _el(xml: str):
    return etree.fromstring(xml.encode())


def _sub(parent, tag):
    return parent.find(f"{{{SAML}}}{tag}")


def _drop_placeholder(el):
    for ph in el.xpath('.//ds:Signature[@Id="placeholder"]', namespaces={"ds": DS}):
        ph.getparent().remove(ph)
    return el


def encode(element_or_bytes) -> str:
    raw = (
        element_or_bytes
        if isinstance(element_or_bytes, bytes)
        else etree.tostring(element_or_bytes)
    )
    return base64.b64encode(raw).decode()


class Env:
    def __init__(self, client, settings, accounts, caplog, meta_path):
        self.client, self.settings, self.accounts = client, settings, accounts
        self.caplog, self.meta_path = caplog, meta_path

    def start(self, next_=None):
        url = "/api/auth/sso/start" + (f"?next={next_}" if next_ is not None else "")
        resp = self.client.get(url)
        assert resp.status_code == 303, resp.text
        loc = urlsplit(resp.headers["location"])
        assert f"{loc.scheme}://{loc.netloc}{loc.path}" == IDP_SSO
        query = parse_qs(loc.query)
        xml = zlib.decompress(base64.b64decode(query["SAMLRequest"][0]), -15)
        return resp, query, xml

    def begin(self):
        resp, query, xml = self.start()
        root = etree.fromstring(xml)
        return root.get("ID"), query["RelayState"][0]

    def post(self, response_b64, state, *, headers=None, cookies=None, raw_body=None):
        if raw_body is not None:
            return self.client.post(
                "/api/auth/sso/acs",
                content=raw_body,
                headers={
                    "Content-Type": "application/x-www-form-urlencoded",
                    **CROSS_SITE,
                    **(headers or {}),
                },
            )
        return self.client.post(
            "/api/auth/sso/acs",
            data={"SAMLResponse": response_b64, "RelayState": state},
            headers={**CROSS_SITE, **(headers or {})},
        )

    def login(self, build=None, *, state=None, **spec):
        """Start a flow, build the response with *build(spec) -> element-or-bytes*."""
        request_id, relay = self.begin()
        s = Spec(spec.pop("request_id", request_id), **spec)
        payload = build(s) if build else sign(_el(assertion_xml(s)))
        # default: signed assertion inside an unsigned response
        if build is None:
            payload = _wrap_unsigned(s, payload)
        return self.post(encode(payload), state if state is not None else relay)

    def audit(self, action="login_failed"):
        return self.accounts.list_audit(action=action)

    def refused(self, resp, reason):
        assert resp.status_code == 303, resp.text
        assert resp.headers["location"] == LOGIN_ERROR
        cookies = "; ".join(v for k, v in resp.headers.multi_items() if k.lower() == "set-cookie")
        assert SESSION not in cookies or f'{SESSION}=""' in cookies
        assert self.client.get("/api/auth/me").json()["authenticated"] is False
        rows = self.audit()
        assert rows, "no login_failed audit row"
        detail = rows[0]["detail"]
        assert detail["method"] == "saml" and detail["reason"] == reason, detail


def _wrap_unsigned(s: Spec, signed_assertion):
    """An unsigned Response around a signed Assertion."""
    response = _el(response_xml(s, assertion="<x/>"))
    _drop_placeholder(response)
    marker = response.find("x")
    idx = list(response).index(marker)
    response.remove(marker)
    response.insert(idx, signed_assertion)
    return response


def signed_assertion(s: Spec, **kw):
    return sign(_el(assertion_xml(s)), **kw)


def signed_response(s: Spec, *, assertion=None, **kw):
    """A signed Response; the Assertion inside it is *assertion* (an element) or unsigned."""
    response = _el(response_xml(s, assertion="<x/>" if assertion is not None else None))
    if assertion is not None:
        marker = response.find("x")
        idx = list(response).index(marker)
        response.remove(marker)
        response.insert(idx, assertion)
    else:
        for ph in response.xpath(
            './/saml:Assertion/ds:Signature[@Id="placeholder"]', namespaces={"saml": SAML, "ds": DS}
        ):
            ph.getparent().remove(ph)
    return sign(response, **kw)


@pytest.fixture(autouse=True)
def _fast(monkeypatch):
    monkeypatch.setattr(acc, "PBKDF2_ROUNDS", 1000)
    monkeypatch.setattr(acc, "_DUMMY_HASH", None)
    monkeypatch.setattr(auth_mod, "FAIL_DELAY_S", 0.0)


@pytest.fixture
def env(isolated_env, monkeypatch, caplog, tmp_path):
    return _build_env(monkeypatch, caplog, tmp_path)


def _build_env(monkeypatch, caplog, tmp_path, *, certs=(CERT,), meta_text=None, **extra):
    meta_path = tmp_path / "idp-metadata.xml"
    meta_path.write_text(meta_text if meta_text is not None else metadata_xml(certs))
    values = {
        "ONTOLOGY_AUTH": "accounts",
        "ONTOLOGY_SSO": "saml",
        "ONTOLOGY_PUBLIC_URL": PUBLIC,
        "ONTOLOGY_SAML_IDP_METADATA": str(meta_path),
        "ONTOLOGY_SSO_DOMAINS": "example.com",
        **extra,
    }
    for k, v in values.items():
        monkeypatch.setenv(k, v)
    settings = Settings.from_env()
    app = web.create_app(settings, runs=RunManager(settings, jobs=dict))
    client = TestClient(app, base_url="https://testserver", follow_redirects=False)
    accounts = Accounts(Store.for_home(settings.home))
    caplog.set_level(logging.DEBUG)
    return Env(client, settings, accounts, caplog, meta_path)


# --- the AuthnRequest and the metadata --------------------------------------------------


def test_start_sends_an_unsigned_authn_request_by_redirect(env):
    resp, query, xml = env.start()
    assert "Signature" not in query and "SigAlg" not in query
    root = etree.fromstring(xml)
    assert root.tag == f"{{{SAMLP}}}AuthnRequest"
    assert root.get("AssertionConsumerServiceURL") == ACS
    assert root.get("ProtocolBinding") == "urn:oasis:names:tc:SAML:2.0:bindings:HTTP-POST"
    assert root.get("Destination") == IDP_SSO and root.get("Version") == "2.0"
    assert re.fullmatch(r"_[0-9a-f]{40}", root.get("ID"))
    assert root.find(f"{{{SAML}}}Issuer").text == SP_ENTITY
    policy = root.find(f"{{{SAMLP}}}NameIDPolicy")
    assert policy.get("Format") == "urn:oasis:names:tc:SAML:1.1:nameid-format:emailAddress"
    assert policy.get("AllowCreate") == "true"
    assert len(query["RelayState"][0]) >= 32


def test_start_cookie_is_cross_site_capable_but_short_lived_and_http_only(env):
    resp, _, _ = env.start()
    cookie = resp.headers["set-cookie"].lower()
    assert "__host-onto_sso=" in cookie and "samesite=none" in cookie
    assert "secure" in cookie and "httponly" in cookie and "path=/" in cookie
    assert "max-age=600" in cookie


def test_sp_metadata(env):
    resp = env.client.get("/api/auth/sso/metadata")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("application/samlmetadata+xml")
    root = etree.fromstring(resp.content)
    assert root.get("entityID") == SP_ENTITY
    sp = root.find("{urn:oasis:names:tc:SAML:2.0:metadata}SPSSODescriptor")
    assert sp.get("WantAssertionsSigned") == "true" and sp.get("AuthnRequestsSigned") == "false"
    acs = sp.find("{urn:oasis:names:tc:SAML:2.0:metadata}AssertionConsumerService")
    assert acs.get("Location") == ACS
    assert acs.get("Binding") == "urn:oasis:names:tc:SAML:2.0:bindings:HTTP-POST"
    fmt = sp.find("{urn:oasis:names:tc:SAML:2.0:metadata}NameIDFormat")
    assert fmt.text == "urn:oasis:names:tc:SAML:1.1:nameid-format:emailAddress"


def test_custom_entity_id(isolated_env, monkeypatch, caplog, tmp_path):
    e = _build_env(monkeypatch, caplog, tmp_path, ONTOLOGY_SAML_ENTITY_ID="urn:onto:sp")
    root = etree.fromstring(e.client.get("/api/auth/sso/metadata").content)
    assert root.get("entityID") == "urn:onto:sp"


# --- happy paths ------------------------------------------------------------------------


def test_signed_assertion_links_existing_user(env):
    user = env.accounts.create_user("kim@example.com", name="Kim")
    resp = env.login()
    assert resp.status_code == 200, resp.text
    assert SESSION in resp.headers["set-cookie"]
    assert "samesite=strict" in resp.headers["set-cookie"].lower()
    assert "default-src 'none'" in resp.headers["content-security-policy"]
    me = env.client.get("/api/auth/me").json()
    assert me["authenticated"] is True and me["user"]["email"] == "kim@example.com"
    linked = env.accounts.by_sso(IDP_ENTITY, "kim@example.com")
    assert linked is not None and linked.id == user.id
    row = env.audit("login_ok")[0]
    assert row["detail"] == {"method": "saml", "how": "linked"}


def test_signed_response_with_unsigned_assertion(env):
    env.accounts.create_user("kim@example.com")

    def build(s):
        return signed_response(s)

    assert env.login(build).status_code == 200


def test_signed_response_and_signed_assertion(env):
    env.accounts.create_user("kim@example.com")

    def build(s):
        inner = _el(assertion_xml(s))
        return signed_response(s, assertion=sign(inner))

    assert env.login(build).status_code == 200


def test_key_rollover_second_metadata_certificate(isolated_env, monkeypatch, caplog, tmp_path):
    e = _build_env(monkeypatch, caplog, tmp_path, certs=(CERT, CERT2))
    e.accounts.create_user("kim@example.com")
    resp = e.login(lambda s: _wrap_unsigned(s, signed_assertion(s, key=KEY2, cert=CERT2)))
    assert resp.status_code == 200, resp.text


def test_ecdsa_signature_is_accepted(isolated_env, monkeypatch, caplog, tmp_path):
    e = _build_env(monkeypatch, caplog, tmp_path, certs=(EC_CERT,))
    e.accounts.create_user("kim@example.com")
    resp = e.login(
        lambda s: _wrap_unsigned(
            s, signed_assertion(s, key=EC_KEY, cert=EC_CERT, alg=SignatureMethod.ECDSA_SHA256)
        )
    )
    assert resp.status_code == 200, resp.text


def test_signature_without_embedded_certificate(env):
    env.accounts.create_user("kim@example.com")
    resp = env.login(lambda s: _wrap_unsigned(s, signed_assertion(s, embed=False)))
    assert resp.status_code == 200, resp.text


def test_auto_create_for_allowed_domain(env):
    resp = env.login(
        lambda s: _wrap_unsigned(
            s, signed_assertion(Spec(s.request_id, name_id="new.person@example.com"))
        ),
    )
    assert resp.status_code == 200, resp.text
    user = env.accounts.by_email("new.person@example.com")
    assert user is not None and user.clearance == "O" and not user.is_admin
    assert env.accounts.by_sso(IDP_ENTITY, "new.person@example.com") is not None
    created = env.audit("user.create")[0]
    assert created["detail"]["via"] == "sso"


def test_subject_is_the_name_id_and_email_may_come_from_an_attribute(env):
    attrs = (
        '<saml:AttributeStatement><saml:Attribute Name="mail"><saml:AttributeValue>'
        "Kim@Example.com</saml:AttributeValue></saml:Attribute>"
        '<saml:Attribute Name="displayName"><saml:AttributeValue>Kim K</saml:AttributeValue>'
        "</saml:Attribute></saml:AttributeStatement>"
    )
    resp = env.login(
        lambda s: _wrap_unsigned(
            s,
            signed_assertion(
                Spec(
                    s.request_id,
                    name_id="opaque-123",
                    name_format="urn:oasis:names:tc:SAML:2.0:nameid-format:persistent",
                    attributes=attrs,
                )
            ),
        )
    )
    assert resp.status_code == 200, resp.text
    user = env.accounts.by_sso(IDP_ENTITY, "opaque-123")
    assert user is not None and user.email == "kim@example.com" and user.name == "Kim K"


def test_next_target_is_kept(env):
    env.accounts.create_user("kim@example.com")
    resp, query, xml = env.start(next_="/ui/p/demo")
    s = Spec(etree.fromstring(xml).get("ID"))
    r = env.post(encode(_wrap_unsigned(s, signed_assertion(s))), query["RelayState"][0])
    assert r.status_code == 200
    assert 'content="0;url=/ui/p/demo"' in r.text


# --- refusals ---------------------------------------------------------------------------


def _unsigned_assertion_in_response(s):
    r = _el(response_xml(s))
    return _drop_placeholder(r)


def test_unsigned_is_refused(env):
    resp = env.login(_unsigned_assertion_in_response)
    env.refused(resp, "unsigned")


def test_signed_by_another_key_is_refused(env):
    env.accounts.create_user("kim@example.com")
    resp = env.login(
        lambda s: _wrap_unsigned(s, signed_assertion(s, key=OTHER_KEY, cert=OTHER_CERT))
    )
    env.refused(resp, "signature")


def test_certificate_embedded_in_the_message_is_never_trusted(env):
    """A message signed by the attacker's key that carries the attacker's certificate."""
    env.accounts.create_user("kim@example.com")
    resp = env.login(lambda s: signed_response(s, key=OTHER_KEY, cert=OTHER_CERT))
    env.refused(resp, "signature")


def test_embedded_certificate_that_differs_from_the_signing_one(env):
    """Signed with the trusted key but carrying another certificate: refused (the stricter
    reading: the message must not disagree with the metadata)."""
    env.accounts.create_user("kim@example.com")
    resp = env.login(lambda s: _wrap_unsigned(s, signed_assertion(s, cert=OTHER_CERT)))
    env.refused(resp, "signature")


def test_signature_wrapping_forged_assertion_before_signed(env):
    env.accounts.create_user("kim@example.com")

    def build(s):
        real = signed_assertion(s)
        forged = _el(assertion_xml(Spec(s.request_id, name_id="admin@example.com")))
        _drop_placeholder(forged)
        response = _wrap_unsigned(s, real)
        response.insert(list(response).index(real), forged)
        return response

    env.refused(env.login(build), "assertion_count")


def test_signature_wrapping_forged_assertion_after_signed(env):
    env.accounts.create_user("kim@example.com")

    def build(s):
        real = signed_assertion(s)
        forged = _drop_placeholder(_el(assertion_xml(Spec(s.request_id, name_id="a@example.com"))))
        response = _wrap_unsigned(s, real)
        response.append(forged)
        return response

    env.refused(env.login(build), "assertion_count")


def test_signature_wrapping_signed_assertion_hidden_in_extensions(env):
    env.accounts.create_user("kim@example.com")
    env.accounts.create_user("admin@example.com")

    def build(s):
        real = signed_assertion(s)
        response = _el(response_xml(s, assertion="<x/>"))
        _drop_placeholder(response)
        marker = response.find("x")
        idx = list(response).index(marker)
        response.remove(marker)
        ext = etree.Element(f"{{{SAMLP}}}Extensions")
        wrapper = etree.SubElement(ext, f"{{{DS}}}Object")
        wrapper.append(real)
        response.insert(idx, ext)
        forged = _drop_placeholder(
            _el(assertion_xml(Spec(s.request_id, name_id="admin@example.com")))
        )
        response.insert(idx + 1, forged)
        return response

    resp = env.login(build)
    assert resp.status_code == 303 and resp.headers["location"] == LOGIN_ERROR
    assert env.audit("login_ok") == []


def test_signature_wrapping_signature_reference_points_elsewhere(env):
    """A Signature that is a child of the forged assertion but references the real one."""
    env.accounts.create_user("kim@example.com")

    def build(s):
        real = signed_assertion(s)
        sig = real.find(f"{{{DS}}}Signature")
        forged = _el(assertion_xml(Spec(s.request_id, name_id="admin@example.com")))
        _drop_placeholder(forged)
        forged.insert(1, copy.deepcopy(sig))
        response = _el(response_xml(s, assertion="<x/>"))
        _drop_placeholder(response)
        marker = response.find("x")
        idx = list(response).index(marker)
        response.remove(marker)
        response.insert(idx, forged)
        ext = etree.SubElement(response, f"{{{SAMLP}}}Extensions")
        ext.append(real)
        return response

    resp = env.login(build)
    assert resp.status_code == 303 and resp.headers["location"] == LOGIN_ERROR
    assert env.audit("login_ok") == []


def test_xml_comment_in_the_name_id_is_refused(env):
    resp = env.login(
        lambda s: _wrap_unsigned(
            s,
            signed_assertion(Spec(s.request_id, name_id_xml="user@example.com<!---->.evil.com")),
        )
    )
    env.refused(resp, "xml_comment")
    assert env.accounts.by_email("user@example.com.evil.com") is None


def test_two_assertions_are_refused(env):
    def build(s):
        response = _wrap_unsigned(s, signed_assertion(s))
        response.append(signed_assertion(Spec(s.request_id)))
        return response

    env.refused(env.login(build), "assertion_count")


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"recipient": "https://evil.example.com/acs"}, "recipient"),
        ({"audience": "https://other.example.com/sp"}, "audience"),
        ({"issuer": "https://evil.example.com/entity"}, "issuer"),
        ({"not_on_or_after": -300}, "expired"),
        ({"not_before": 600, "not_on_or_after": 900}, "not_yet_valid"),
        ({"subject_irt": None}, "in_response_to"),
        ({"subject_irt": "_other"}, "in_response_to"),
    ],
)
def test_assertion_conditions_are_refused(env, change, reason):
    env.accounts.create_user("kim@example.com")
    resp = env.login(lambda s: _wrap_unsigned(s, signed_assertion(Spec(s.request_id, **change))))
    env.refused(resp, reason)


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"destination": "https://evil.example.com/acs"}, "destination"),
        ({"destination": None}, "destination"),
        ({"in_response_to": None}, "in_response_to"),
        ({"in_response_to": "_other", "subject_irt": "_other"}, "in_response_to"),
        ({"status": "urn:oasis:names:tc:SAML:2.0:status:Requester"}, "status"),
        ({"issuer": "https://evil.example.com/entity"}, "issuer"),
    ],
)
def test_signed_response_attributes_are_refused(env, change, reason):
    env.accounts.create_user("kim@example.com")

    def build(s):
        t = Spec(s.request_id, **change)
        return signed_response(t)

    env.refused(env.login(build), reason)


def test_unsigned_response_with_bad_status_is_refused_even_around_a_signed_assertion(env):
    env.accounts.create_user("kim@example.com")

    def build(s):
        t = Spec(s.request_id, status="urn:oasis:names:tc:SAML:2.0:status:Responder")
        return _wrap_unsigned(t, signed_assertion(s))

    env.refused(env.login(build), "status")


def test_unknown_condition_is_refused(env):
    env.accounts.create_user("kim@example.com")
    cond = '<saml:Condition xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"/>'
    resp = env.login(
        lambda s: _wrap_unsigned(s, signed_assertion(Spec(s.request_id, extra_conditions=cond)))
    )
    env.refused(resp, "condition")


def test_transient_name_id_is_refused(env):
    resp = env.login(
        lambda s: _wrap_unsigned(
            s,
            signed_assertion(
                Spec(
                    s.request_id,
                    name_format="urn:oasis:names:tc:SAML:2.0:nameid-format:transient",
                )
            ),
        )
    )
    env.refused(resp, "name_id")


def test_encrypted_assertion_is_refused(env):
    def build(s):
        return _signed_encrypted(Spec(s.request_id, encrypted=True))

    env.refused(env.login(build), "encrypted_assertion")


def _signed_encrypted(s):
    response = _el(response_xml(s))
    return sign(response)


def test_relay_state_unknown_is_refused(env):
    env.accounts.create_user("kim@example.com")
    resp = env.login(state="x" * 43)
    env.refused(resp, "state")


def test_relay_state_missing_is_refused(env):
    env.accounts.create_user("kim@example.com")
    resp = env.login(state="")
    env.refused(resp, "state")


def test_relay_state_of_the_oidc_flow_is_refused(env):
    env.accounts.create_user("kim@example.com")
    env.accounts.sso_put_state("o" * 43, "oidc", {"bind": "x"}, ttl=timedelta(minutes=10))
    resp = env.login(state="o" * 43)
    env.refused(resp, "state")


def test_relay_state_expired_is_refused(env):
    env.accounts.create_user("kim@example.com")
    request_id, relay = env.begin()
    with env.accounts.store._conn() as conn:
        conn.execute("UPDATE sso_states SET expires_at = '2000-01-01T00:00:00+00:00'")
    s = Spec(request_id)
    resp = env.post(encode(_wrap_unsigned(s, signed_assertion(s))), relay)
    env.refused(resp, "state")


def test_replayed_response_is_refused(env):
    env.accounts.create_user("kim@example.com")
    request_id, relay = env.begin()
    s = Spec(request_id)
    body = encode(_wrap_unsigned(s, signed_assertion(s)))
    assert env.post(body, relay).status_code == 200
    env.client.cookies.clear()
    replay = env.post(body, relay)
    env.refused(replay, "state")


def test_response_for_another_request_is_refused(env):
    """A valid response for flow A delivered with the state (and cookie) of flow B."""
    env.accounts.create_user("kim@example.com")
    id_a, relay_a = env.begin()
    id_b, relay_b = env.begin()
    s = Spec(id_a)
    resp = env.post(encode(_wrap_unsigned(s, signed_assertion(s))), relay_b)
    env.refused(resp, "in_response_to")


def test_login_csrf_without_the_binding_cookie_is_refused(env):
    env.accounts.create_user("kim@example.com")
    request_id, relay = env.begin()
    env.client.cookies.clear()  # the victim's browser never started this flow
    s = Spec(request_id)
    resp = env.post(encode(_wrap_unsigned(s, signed_assertion(s))), relay)
    env.refused(resp, "binding")


def test_login_csrf_with_the_cookie_of_another_flow_is_refused(env):
    env.accounts.create_user("kim@example.com")
    request_id, relay = env.begin()  # the attacker's flow
    env.client.cookies.clear()
    env.begin()  # the victim's own flow: its cookie is the one in the jar
    s = Spec(request_id)
    resp = env.post(encode(_wrap_unsigned(s, signed_assertion(s))), relay)
    env.refused(resp, "binding")


def test_sha1_signature_is_refused(env, monkeypatch):
    # signxml refuses to sign with SHA-1 by default: the test IdP is a bad one
    monkeypatch.setattr(XMLSigner, "check_deprecated_methods", lambda self: None)
    env.accounts.create_user("kim@example.com")

    def build(s):
        return _wrap_unsigned(
            s,
            signed_assertion(s, alg=SignatureMethod.RSA_SHA1, digest=DigestAlgorithm.SHA1),
        )

    env.refused(env.login(build), "signature")


def test_inclusive_c14n_is_refused(env):
    env.accounts.create_user("kim@example.com")
    resp = env.login(
        lambda s: _wrap_unsigned(
            s, signed_assertion(s, c14n=CanonicalizationMethod.CANONICAL_XML_1_1)
        )
    )
    env.refused(resp, "signature")


def test_doctype_and_entities_are_refused(env):
    env.accounts.create_user("kim@example.com")
    request_id, relay = env.begin()
    xxe = (
        b'<?xml version="1.0"?><!DOCTYPE r [<!ENTITY x SYSTEM "file:///etc/passwd">]>'
        b'<samlp:Response xmlns:samlp="' + SAMLP.encode() + b'">&x;</samlp:Response>'
    )
    resp = env.post(encode(xxe), relay)
    env.refused(resp, "doctype")
    assert "root:" not in resp.text


def test_doctype_in_utf16_is_refused(env):
    env.accounts.create_user("kim@example.com")
    request_id, relay = env.begin()
    doc = '<?xml version="1.0" encoding="UTF-16"?><!DOCTYPE r [<!ENTITY x "y">]><r>&x;</r>'
    resp = env.post(encode(doc.encode("utf-16")), relay)
    assert resp.status_code == 303 and resp.headers["location"] == LOGIN_ERROR
    assert env.audit("login_ok") == []


def test_oversized_body_is_refused(env):
    request_id, relay = env.begin()
    resp = env.post(None, relay, raw_body=b"SAMLResponse=" + b"A" * 600_000)
    env.refused(resp, "too_large")


def test_oversized_xml_after_decoding_is_refused(env):
    request_id, relay = env.begin()
    big = b"<a>" + b"x" * 300_000 + b"</a>"
    env.refused(env.post(encode(big), relay), "too_large")


def test_garbage_is_refused(env):
    request_id, relay = env.begin()
    env.refused(env.post("!!!not base64!!!", relay), "malformed")


def test_not_a_response_root_is_refused(env):
    request_id, relay = env.begin()
    s = Spec(request_id)
    env.refused(env.post(encode(signed_assertion(s)), relay), "malformed")


def test_disabled_user_is_refused(env):
    user = env.accounts.create_user("kim@example.com")
    env.accounts.disable(user.id)
    env.refused(env.login(), "disabled")


def test_unknown_domain_without_account_is_refused(env):
    resp = env.login(
        lambda s: _wrap_unsigned(
            s, signed_assertion(Spec(s.request_id, name_id="x@other.example.org"))
        )
    )
    env.refused(resp, "no_account")


def test_no_assertion_text_in_logs_or_bodies(env):
    marker = "needle-9f3a@example.org"
    resp = env.login(
        lambda s: _wrap_unsigned(s, signed_assertion(Spec(s.request_id, name_id=marker)))
    )
    assert marker not in resp.text
    logs = "\n".join(r.getMessage() for r in env.caplog.records)
    assert marker not in logs


# --- the route: cross-origin exemption, host, off modes ---------------------------------


def test_acs_accepts_a_cross_site_post_but_other_auth_posts_do_not(env):
    request_id, relay = env.begin()
    resp = env.client.post(
        "/api/auth/sso/acs",
        data={"SAMLResponse": "x", "RelayState": relay},
        headers=CROSS_SITE,
    )
    assert resp.status_code == 303  # reached the handler (refused there), not the guard
    for path in ("/api/auth/login", "/api/auth/logout", "/api/auth/sso/acs/"):
        r = env.client.post(path, json={}, headers=CROSS_SITE)
        assert r.status_code == 403 and r.json()["error"] == "cross_origin", path
    r = env.client.put("/api/auth/sso/acs", headers=CROSS_SITE)
    assert r.status_code in (403, 405)
    r = env.client.get("/api/auth/sso/acs", headers=CROSS_SITE)
    assert r.status_code == 405


def test_acs_with_a_wrong_host_is_still_refused(env):
    resp = env.client.post(
        "/api/auth/sso/acs",
        data={"SAMLResponse": "x", "RelayState": "y"},
        headers={**CROSS_SITE, "Host": "evil.example.com"},
    )
    assert resp.status_code == 403


def test_off_and_oidc_modes_answer_as_off(isolated_env, monkeypatch):
    monkeypatch.setenv("ONTOLOGY_AUTH", "accounts")
    settings = Settings.from_env()
    app = web.create_app(settings, runs=RunManager(settings, jobs=dict))
    client = TestClient(app, base_url="https://testserver", follow_redirects=False)
    for path, method in (("/api/auth/sso/acs", "post"), ("/api/auth/sso/metadata", "get")):
        resp = getattr(client, method)(path)
        assert resp.status_code == 404 and resp.json()["error"] == "sso_off", path


def test_saml_provider_ignores_the_oidc_callback(env):
    resp = env.client.get("/api/auth/sso/callback?code=x&state=y")
    assert resp.status_code == 404


def test_oidc_mode_has_no_saml_routes(isolated_env, monkeypatch):
    for k, v in {
        "ONTOLOGY_AUTH": "accounts",
        "ONTOLOGY_SSO": "oidc",
        "ONTOLOGY_PUBLIC_URL": PUBLIC,
        "ONTOLOGY_OIDC_ISSUER": "https://idp.example.com",
        "ONTOLOGY_OIDC_CLIENT_ID": "c",
        "ONTOLOGY_OIDC_CLIENT_SECRET": "s",
    }.items():
        monkeypatch.setenv(k, v)
    settings = Settings.from_env()
    app = web.create_app(settings, runs=RunManager(settings, jobs=dict))
    client = TestClient(app, base_url="https://testserver", follow_redirects=False)
    for path, method in (("/api/auth/sso/acs", "post"), ("/api/auth/sso/metadata", "get")):
        resp = getattr(client, method)(path, headers=CROSS_SITE if method == "post" else None)
        assert resp.status_code in (403, 404), path
        assert resp.status_code != 200


def test_me_reports_sso_enabled(env):
    me = env.client.get("/api/auth/me").json()
    assert me["sso"]["enabled"] is True and me["password_login"] is True


# --- the IdP metadata file --------------------------------------------------------------


def test_metadata_parser_reads_entity_sso_and_all_signing_certificates(tmp_path):
    path = tmp_path / "m.xml"
    path.write_text(metadata_xml((CERT, CERT2)))
    meta = saml_mod.load_idp_metadata(str(path))
    assert meta.entity_id == IDP_ENTITY and meta.sso_url == IDP_SSO
    assert len(meta.certificates) == 2


@pytest.mark.parametrize(
    "text",
    [
        "",
        "<not-xml",
        '<!DOCTYPE x [<!ENTITY a "b">]><x/>',
        "<a/>",
        metadata_xml(binding="urn:oasis:names:tc:SAML:2.0:bindings:HTTP-POST"),
        metadata_xml(sso="javascript:alert(1)"),
        metadata_xml(certs=()),
    ],
)
def test_metadata_parser_refuses_bad_files(tmp_path, text):
    path = tmp_path / "m.xml"
    path.write_text(text)
    with pytest.raises(saml_mod.SamlConfigError):
        saml_mod.load_idp_metadata(str(path))


def test_metadata_parser_missing_file(tmp_path):
    with pytest.raises(saml_mod.SamlConfigError):
        saml_mod.load_idp_metadata(str(tmp_path / "nope.xml"))


def test_bad_metadata_means_no_provider_and_start_answers_503(
    isolated_env, monkeypatch, caplog, tmp_path
):
    e = _build_env(monkeypatch, caplog, tmp_path, meta_text="<broken")
    assert e.client.get("/api/auth/sso/start").status_code == 503
    assert e.client.get("/api/auth/me").json()["sso"]["enabled"] is False


def test_doctor_check_reports_missing_and_expired(isolated_env, monkeypatch, caplog, tmp_path):
    from ontology import doctor

    e = _build_env(monkeypatch, caplog, tmp_path)
    check = doctor.check_sso(e.settings)
    assert check.status == "OK" and "saml" in check.detail
    expired = _cert(KEY, days=-2)
    e.meta_path.write_text(metadata_xml((expired,)))
    check = doctor.check_sso(e.settings)
    assert check.status == "WARN" and "expire" in check.detail
    e.meta_path.write_text("<broken")
    check = doctor.check_sso(e.settings)
    assert check.status == "WARN"
    e.meta_path.unlink()
    assert doctor.check_sso(e.settings).status == "WARN"


def test_digest_helper_is_used_for_binding_only(env):
    # the binding cookie is stored as a SHA-256 hash, never raw
    resp, _, _ = env.start()
    raw = resp.cookies.get("__Host-onto_sso")
    with env.accounts.store._conn() as conn:
        rows = conn.execute("SELECT data_json FROM sso_states").fetchall()
    assert raw and raw not in rows[0]["data_json"]
    assert hashlib.sha256(raw.encode()).hexdigest() in rows[0]["data_json"]


# --- M2: linking an identity to an existing account ----------------------------------------


def test_admin_accounts_are_never_linked_automatically(env):
    admin = env.accounts.create_user("kim@example.com", is_admin=True)
    env.refused(env.login(), "admin_link_not_allowed")
    assert env.accounts.get(admin.id).sso_subject is None


def test_allow_link_lets_an_admin_link_once_then_is_consumed(env):
    admin = env.accounts.create_user("kim@example.com", is_admin=True)
    env.accounts.allow_sso_link(admin.id)
    assert env.login().status_code == 200
    linked = env.accounts.get(admin.id)
    assert linked.sso_subject == "kim@example.com" and linked.sso_link_allowed is False
    env.client.cookies.clear()
    env.accounts.unlink_sso(admin.id)
    env.refused(env.login(), "admin_link_not_allowed")


def test_a_domain_that_is_not_allowed_never_links(env):
    user = env.accounts.create_user("kim@other.org")
    env.refused(env.login(name_id="kim@other.org"), "domain_not_allowed")
    env.accounts.allow_sso_link(user.id)
    env.refused(env.login(name_id="kim@other.org"), "domain_not_allowed")
    assert env.accounts.get(user.id).sso_subject is None


def test_no_domains_means_no_linking_either(isolated_env, monkeypatch, caplog, tmp_path):
    e = _build_env(monkeypatch, caplog, tmp_path, ONTOLOGY_SSO_DOMAINS="")
    user = e.accounts.create_user("kim@example.com")
    e.refused(e.login(), "domain_not_allowed")
    assert e.accounts.get(user.id).sso_subject is None
