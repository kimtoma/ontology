# SPDX-License-Identifier: MIT
"""SAML 2.0 single sign-on (SP-initiated, HTTP-Redirect request, HTTP-POST response).

Trust model, in one paragraph: the only thing believed is an element whose signature
``signxml`` verified against a certificate from the IdP *metadata file* (never one carried
in the message). The verified element is what every later check reads; the rest of the
document is ignored (an unsigned ``Response`` is read only to refuse more, never to allow).
The parser is hardened (no DTD, no entities, no network); comments and processing
instructions inside the signed element are refused; SHA-1 and inclusive canonicalisation
are refused; encrypted assertions are refused (the IdP must send signed, unencrypted
assertions over TLS). Every failure raises :class:`SSOError` with a fixed reason code.
"""

from __future__ import annotations

import base64
import binascii
import logging
import re
import secrets
import threading
import time
import zlib
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlencode, urlsplit
from xml.sax.saxutils import escape, quoteattr

from cryptography import x509
from cryptography.hazmat.primitives import serialization
from lxml import etree
from signxml import (
    CanonicalizationMethod,
    DigestAlgorithm,
    SignatureConfiguration,
    SignatureMethod,
    XMLVerifier,
)

from ontology.config import Settings
from ontology.web.sso import Identity, SSOError

# signxml logs the canonicalised document (the assertion) at DEBUG: never let that out
logging.getLogger("signxml").setLevel(logging.WARNING)

NS_SAMLP = "urn:oasis:names:tc:SAML:2.0:protocol"
NS_SAML = "urn:oasis:names:tc:SAML:2.0:assertion"
NS_DS = "http://www.w3.org/2000/09/xmldsig#"
NS_MD = "urn:oasis:names:tc:SAML:2.0:metadata"
BINDING_REDIRECT = "urn:oasis:names:tc:SAML:2.0:bindings:HTTP-Redirect"
BINDING_POST = "urn:oasis:names:tc:SAML:2.0:bindings:HTTP-POST"
NAMEID_EMAIL = "urn:oasis:names:tc:SAML:1.1:nameid-format:emailAddress"
NAMEID_TRANSIENT = "urn:oasis:names:tc:SAML:2.0:nameid-format:transient"
STATUS_SUCCESS = "urn:oasis:names:tc:SAML:2.0:status:Success"
CM_BEARER = "urn:oasis:names:tc:SAML:2.0:cm:bearer"
EXC_C14N = (
    CanonicalizationMethod.EXCLUSIVE_XML_CANONICALIZATION_1_0.value,
    CanonicalizationMethod.EXCLUSIVE_XML_CANONICALIZATION_1_0_WITH_COMMENTS.value,
)

#: Largest decoded XML document and the matching form-body limit (base64 adds a third).
XML_MAX_BYTES = 256 * 1024
BODY_MAX_BYTES = 400 * 1024
METADATA_MAX_BYTES = 1024 * 1024
LEEWAY = timedelta(seconds=60)
ID_MAX = 256
LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")

EMAIL_ATTRIBUTES = (
    "email",
    "mail",
    "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/emailaddress",
    "urn:oid:0.9.2342.19200300.100.1.3",
)
NAME_ATTRIBUTES = (
    "displayName",
    "name",
    "http://schemas.xmlsoap.org/ws/2005/05/identity/claims/name",
    "urn:oid:2.16.840.1.113730.3.1.241",
)

#: RSA/ECDSA with SHA-2 only (no SHA-1, no HMAC, no DSA); one reference per signature.
_SIGNATURE_CONFIG = SignatureConfiguration(
    require_x509=True,
    location="./",
    expect_references=1,
    signature_methods=frozenset(
        {
            SignatureMethod.RSA_SHA256,
            SignatureMethod.RSA_SHA384,
            SignatureMethod.RSA_SHA512,
            SignatureMethod.ECDSA_SHA256,
            SignatureMethod.ECDSA_SHA384,
            SignatureMethod.ECDSA_SHA512,
        }
    ),
    digest_algorithms=frozenset(
        {DigestAlgorithm.SHA256, DigestAlgorithm.SHA384, DigestAlgorithm.SHA512}
    ),
)


class SamlConfigError(Exception):
    """The IdP metadata file is missing or unusable (a clear message for startup/doctor)."""


def _parser() -> etree.XMLParser:
    return etree.XMLParser(
        resolve_entities=False,
        no_network=True,
        dtd_validation=False,
        load_dtd=False,
        huge_tree=False,
        remove_comments=False,
        remove_pis=False,
    )


def _q(ns: str, tag: str) -> str:
    return f"{{{ns}}}{tag}"


def _has_doctype(root: Any, raw: bytes) -> bool:
    upper = raw.upper()
    if b"<!DOCTYPE" in upper or b"<!ENTITY" in upper:
        return True
    info = root.getroottree().docinfo
    if info.doctype or info.internalDTD is not None or info.externalDTD is not None:
        return True
    return any(True for _ in root.iter(etree.Entity))


# --- the IdP metadata file ----------------------------------------------------------------


@dataclass(frozen=True)
class IdPMetadata:
    entity_id: str
    sso_url: str
    certificates: tuple[x509.Certificate, ...]


def _idp_url_ok(url: str) -> bool:
    parts = urlsplit(url)
    if not parts.netloc or parts.fragment:
        return False
    if parts.scheme == "https":
        return True
    return parts.scheme == "http" and (parts.hostname or "") in LOCAL_HOSTS


def load_idp_metadata(path: str) -> IdPMetadata:
    """Parse the IdP metadata file: entityID, the HTTP-Redirect ``SingleSignOnService`` and
    every signing certificate (several = key rollover). Raises :class:`SamlConfigError`."""
    file = Path(path).expanduser()
    try:
        raw = file.read_bytes()
    except OSError as exc:
        raise SamlConfigError(f"cannot read the IdP metadata file {file}: {exc.strerror}") from exc
    if not raw.strip() or len(raw) > METADATA_MAX_BYTES:
        raise SamlConfigError("the IdP metadata file is empty or too large")
    try:
        root = etree.fromstring(raw, _parser())
    except etree.XMLSyntaxError as exc:
        raise SamlConfigError("the IdP metadata file is not well-formed XML") from exc
    if _has_doctype(root, raw):
        raise SamlConfigError("the IdP metadata file must not contain a DOCTYPE or entities")
    entities = [root] if root.tag == _q(NS_MD, "EntityDescriptor") else []
    if root.tag == _q(NS_MD, "EntitiesDescriptor"):
        entities = root.findall(_q(NS_MD, "EntityDescriptor"))
    entities = [e for e in entities if e.find(_q(NS_MD, "IDPSSODescriptor")) is not None]
    if len(entities) != 1:
        raise SamlConfigError("the IdP metadata must describe exactly one identity provider")
    entity = entities[0]
    entity_id = (entity.get("entityID") or "").strip()
    if not entity_id:
        raise SamlConfigError("the IdP metadata has no entityID")
    idp = entity.find(_q(NS_MD, "IDPSSODescriptor"))
    sso_urls = [
        s.get("Location", "")
        for s in idp.findall(_q(NS_MD, "SingleSignOnService"))
        if s.get("Binding") == BINDING_REDIRECT
    ]
    if not sso_urls or not _idp_url_ok(sso_urls[0]):
        raise SamlConfigError(
            "the IdP metadata needs an https SingleSignOnService with the HTTP-Redirect binding"
        )
    certs: list[x509.Certificate] = []
    for key in idp.findall(_q(NS_MD, "KeyDescriptor")):
        if key.get("use", "signing") != "signing":
            continue
        for node in key.iter(_q(NS_DS, "X509Certificate")):
            try:
                der = base64.b64decode("".join((node.text or "").split()), validate=True)
                certs.append(x509.load_der_x509_certificate(der))
            except (binascii.Error, ValueError) as exc:
                raise SamlConfigError("the IdP metadata has an unreadable certificate") from exc
    if not certs:
        raise SamlConfigError("the IdP metadata has no signing certificate")
    return IdPMetadata(entity_id, sso_urls[0], tuple(certs))


# --- time ---------------------------------------------------------------------------------

_DATETIME_RE = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d{1,9})?(Z|[+-]\d\d:\d\d)")


def _now() -> datetime:
    return datetime.fromtimestamp(time.time(), UTC)


def _parse_time(value: str | None, reason: str) -> datetime:
    if not value or not _DATETIME_RE.fullmatch(value):
        raise SSOError(reason)
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise SSOError(reason) from exc
    return parsed.astimezone(UTC)


def _check_window(node: Any, *, require_end: bool) -> datetime | None:
    """NotBefore/NotOnOrAfter of *node* against now with the leeway; returns the end."""
    now = _now()
    before, end = node.get("NotBefore"), node.get("NotOnOrAfter")
    if before is not None and now + LEEWAY < _parse_time(before, "not_yet_valid"):
        raise SSOError("not_yet_valid")
    if end is None:
        if require_end:
            raise SSOError("expired")
        return None
    end_at = _parse_time(end, "expired")
    if now - LEEWAY >= end_at:
        raise SSOError("expired")
    return end_at


# --- the provider -------------------------------------------------------------------------


class SAMLProvider:
    """SP side of SAML 2.0 Web Browser SSO against one IdP (see the module docstring)."""

    kind = "saml"

    def __init__(self, settings: Settings, metadata: IdPMetadata | None = None) -> None:
        self.metadata = metadata or load_idp_metadata(settings.saml_idp_metadata)
        self.entity_id = settings.saml_entity_id
        self._settings = settings
        self.acs_url = f"{settings.public_url}/api/auth/sso/acs"
        self._lock = threading.Lock()
        self._seen: dict[str, datetime] = {}  # assertion ids until they expire (this process)

    # -- SP side documents --

    def sp_metadata(self) -> bytes:
        doc = (
            f'<md:EntityDescriptor xmlns:md="{NS_MD}" entityID={quoteattr(self.entity_id)}>'
            f'<md:SPSSODescriptor AuthnRequestsSigned="false" WantAssertionsSigned="true" '
            f'protocolSupportEnumeration="{NS_SAMLP}">'
            f"<md:NameIDFormat>{NAMEID_EMAIL}</md:NameIDFormat>"
            f'<md:AssertionConsumerService Binding="{BINDING_POST}" '
            f'Location={quoteattr(self.acs_url)} index="0" isDefault="true"/>'
            "</md:SPSSODescriptor></md:EntityDescriptor>"
        )
        return ('<?xml version="1.0" encoding="UTF-8"?>' + doc).encode()

    def begin(self, state: str, data: dict[str, Any]) -> str:
        request_id = "_" + secrets.token_hex(20)
        data["request_id"] = request_id
        issued = _now().strftime("%Y-%m-%dT%H:%M:%SZ")
        xml = (
            f'<samlp:AuthnRequest xmlns:samlp="{NS_SAMLP}" xmlns:saml="{NS_SAML}" '
            f'ID="{request_id}" Version="2.0" IssueInstant="{issued}" '
            f"Destination={quoteattr(self.metadata.sso_url)} "
            f'ProtocolBinding="{BINDING_POST}" '
            f"AssertionConsumerServiceURL={quoteattr(self.acs_url)}>"
            f"<saml:Issuer>{escape(self.entity_id)}</saml:Issuer>"
            f'<samlp:NameIDPolicy Format="{NAMEID_EMAIL}" AllowCreate="true"/>'
            "</samlp:AuthnRequest>"
        )
        deflater = zlib.compressobj(9, zlib.DEFLATED, -15)
        packed = deflater.compress(xml.encode()) + deflater.flush()
        query = urlencode(
            {"SAMLRequest": base64.b64encode(packed).decode(), "RelayState": state},
            quote_via=quote,
        )
        base = self.metadata.sso_url
        return base + ("&" if urlsplit(base).query else "?") + query

    # -- the response --

    def complete(self, params: Mapping[str, str], data: dict[str, Any]) -> Identity:
        request_id = data.get("request_id")
        if not isinstance(request_id, str) or not request_id:
            raise SSOError("state_data")
        raw = self._decode(params.get("SAMLResponse") or "")
        root = self._parse(raw)
        if root.tag != _q(NS_SAMLP, "Response"):
            raise SSOError("malformed")
        if any(True for _ in root.iter(_q(NS_SAML, "EncryptedAssertion"))):
            raise SSOError("encrypted_assertion")
        # whatever the unsigned envelope says can only make us refuse, never accept
        self._check_response_attrs(root, request_id, signed=False)
        signed, assertion, response_signed = self._select_signed(root)
        for node in signed.iter():
            if node.tag is etree.Comment or node.tag is etree.ProcessingInstruction:
                raise SSOError("xml_comment")
        if response_signed:
            self._check_response_attrs(signed, request_id, signed=True)
        return self._identity(assertion, request_id)

    @staticmethod
    def _decode(value: str) -> bytes:
        if not value:
            raise SSOError("malformed")
        if len(value) > XML_MAX_BYTES * 4 // 3 + 8:
            raise SSOError("too_large")
        try:
            raw = base64.b64decode("".join(value.split()), validate=True)
        except (binascii.Error, ValueError) as exc:
            raise SSOError("malformed") from exc
        if len(raw) > XML_MAX_BYTES:
            raise SSOError("too_large")
        return raw

    @staticmethod
    def _parse(raw: bytes) -> Any:
        upper = raw.upper()
        if b"<!DOCTYPE" in upper or b"<!ENTITY" in upper:
            raise SSOError("doctype")
        try:
            root = etree.fromstring(raw, _parser())
        except (etree.XMLSyntaxError, ValueError) as exc:
            raise SSOError("malformed") from exc
        if _has_doctype(root, raw):
            raise SSOError("doctype")
        return root

    # -- which element is signed --

    def _select_signed(self, root: Any) -> tuple[Any, Any, bool]:
        """``(signed element, the one assertion inside it, whether it is the Response)``.
        Only a signature that is a *direct child* of the element it signs counts; the element
        handed back is the one signxml verified, never a node of the original tree."""
        sig_tag = _q(NS_DS, "Signature")
        assertion_tag = _q(NS_SAML, "Assertion")
        response_sigs = root.findall(sig_tag)
        if len(response_sigs) > 1:
            raise SSOError("signature")
        if response_sigs:
            signed = self._verify(root)
            if signed.tag != root.tag:
                raise SSOError("signature")
            assertions = signed.findall(assertion_tag)
            if len(assertions) != 1 or len(list(signed.iter(assertion_tag))) != 1:
                raise SSOError("assertion_count")
            return signed, assertions[0], True
        assertions = root.findall(assertion_tag)
        if len(assertions) != 1 or len(list(root.iter(assertion_tag))) != 1:
            raise SSOError("assertion_count")
        candidate = assertions[0]
        if len(candidate.findall(sig_tag)) != 1:
            raise SSOError("unsigned")
        signed = self._verify(candidate)
        if signed.tag != assertion_tag or len(list(signed.iter(assertion_tag))) != 1:
            raise SSOError("signature")
        return signed, signed, False

    def _verify(self, element: Any) -> Any:
        """Verify *element* (whose direct child is the signature) against each metadata
        certificate; the message's own certificate is never used. Returns the signed
        element signxml extracted."""
        wanted_id = element.get("ID")
        if not wanted_id or len(wanted_id) > ID_MAX:
            raise SSOError("unsigned")
        subtree = etree.fromstring(etree.tostring(element), _parser())
        if any(
            n.tag is etree.Comment or n.tag is etree.ProcessingInstruction for n in subtree.iter()
        ):
            # canonicalisation drops comments, so the signature would still verify: the
            # classic ``user@a.com<!---->.evil.com`` truncation. Refuse any such message.
            raise SSOError("xml_comment")
        if sum(1 for n in subtree.iter() if n.get("ID") == wanted_id) != 1:
            raise SSOError("signature")  # a duplicate ID is a wrapping attempt
        for cert in self.metadata.certificates:
            pem = cert.public_bytes(serialization.Encoding.PEM).decode()
            try:
                result = XMLVerifier().verify(
                    subtree,
                    x509_cert=pem,
                    expect_config=_SIGNATURE_CONFIG,
                    id_attribute="ID",
                )
            except Exception:  # signature, digest, certificate validity, schema: all refuse
                continue
            signed = result.signed_xml
            if (
                not isinstance(signed, etree._Element)
                or signed.get("ID") != wanted_id
                or signed.tag != element.tag
            ):
                raise SSOError("signature")
            sig = result.signature_xml
            c14n = sig.find(f"{_q(NS_DS, 'SignedInfo')}/{_q(NS_DS, 'CanonicalizationMethod')}")
            if c14n is None or c14n.get("Algorithm") not in EXC_C14N:
                raise SSOError("signature")
            if not self._embedded_matches(sig, cert):
                raise SSOError("signature")
            return signed
        raise SSOError("signature")

    @staticmethod
    def _embedded_matches(signature: Any, cert: x509.Certificate) -> bool:
        """A certificate carried in the message is ignored for trust; but one that differs
        from the metadata certificate that verified the signature is refused (stricter)."""
        der = cert.public_bytes(serialization.Encoding.DER)
        for node in signature.iter(_q(NS_DS, "X509Certificate")):
            try:
                carried = base64.b64decode("".join((node.text or "").split()), validate=True)
            except (binascii.Error, ValueError):
                return False
            if carried != der:
                return False
        return True

    # -- checks on signed data --

    def _check_response_attrs(self, node: Any, request_id: str, *, signed: bool) -> None:
        destination = node.get("Destination")
        if (destination is None and signed) or (
            destination is not None and destination != self.acs_url
        ):
            raise SSOError("destination")
        irt = node.get("InResponseTo")
        if (irt is None and signed) or (irt is not None and irt != request_id):
            raise SSOError("in_response_to")
        status = node.find(f"{_q(NS_SAMLP, 'Status')}/{_q(NS_SAMLP, 'StatusCode')}")
        if status is None:
            if signed:
                raise SSOError("status")
        elif status.get("Value") != STATUS_SUCCESS:
            raise SSOError("status")
        issuer = node.find(_q(NS_SAML, "Issuer"))
        if issuer is not None and (issuer.text or "").strip() != self.metadata.entity_id:
            raise SSOError("issuer")

    @staticmethod
    def _text(node: Any, reason: str) -> str:
        if len(node) or node.text is None:
            raise SSOError(reason)
        return node.text

    def _identity(self, assertion: Any, request_id: str) -> Identity:
        if assertion.get("Version") != "2.0":
            raise SSOError("malformed")
        assertion_id = assertion.get("ID") or ""
        issuer = assertion.find(_q(NS_SAML, "Issuer"))
        if issuer is None or (issuer.text or "").strip() != self.metadata.entity_id:
            raise SSOError("issuer")
        end = self._check_conditions(assertion)
        self._check_confirmation(assertion, request_id)
        name_id = assertion.find(f"{_q(NS_SAML, 'Subject')}/{_q(NS_SAML, 'NameID')}")
        if name_id is None:
            raise SSOError("name_id")
        subject = self._text(name_id, "name_id")
        fmt = name_id.get("Format", "")
        if not subject.strip() or len(subject) > 255 or fmt == NAMEID_TRANSIENT:
            raise SSOError("name_id")
        attrs = self._attributes(assertion)
        email = ""
        if fmt == NAMEID_EMAIL:
            email = subject
        else:
            for key in EMAIL_ATTRIBUTES:
                values = attrs.get(key)
                if values:
                    if len(set(values)) != 1:
                        raise SSOError("no_email")
                    email = values[0]
                    break
        if not email.strip():
            raise SSOError("no_email")
        name = ""
        for key in NAME_ATTRIBUTES:
            if attrs.get(key):
                name = attrs[key][0].strip()[:200]
                break
        self._remember(assertion_id, end)
        return Identity(
            issuer=self.metadata.entity_id,
            subject=subject,
            email=email.strip().lower(),
            email_verified=True,  # the signed assertion is the IdP's statement (design)
            name=name,
        )

    def _check_conditions(self, assertion: Any) -> datetime:
        conditions = assertion.findall(_q(NS_SAML, "Conditions"))
        if len(conditions) != 1:
            raise SSOError("conditions")
        cond = conditions[0]
        end = _check_window(cond, require_end=True)
        restrictions = 0
        for child in cond:
            if child.tag == _q(NS_SAML, "AudienceRestriction"):
                restrictions += 1
                audiences = [(a.text or "").strip() for a in child.findall(_q(NS_SAML, "Audience"))]
                if self.entity_id not in audiences:
                    raise SSOError("audience")
            elif child.tag not in (_q(NS_SAML, "OneTimeUse"), _q(NS_SAML, "ProxyRestriction")):
                raise SSOError("condition")  # unknown condition: indeterminate = refuse
        if restrictions == 0:
            raise SSOError("audience")
        if end is None:
            raise SSOError("expired")
        return end

    def _check_confirmation(self, assertion: Any, request_id: str) -> None:
        subject = assertion.find(_q(NS_SAML, "Subject"))
        confirmations = (
            subject.findall(_q(NS_SAML, "SubjectConfirmation")) if subject is not None else []
        )
        reason = "recipient"
        for conf in confirmations:
            if conf.get("Method") != CM_BEARER:
                continue
            data = conf.find(_q(NS_SAML, "SubjectConfirmationData"))
            if data is None:
                continue
            if data.get("Recipient") != self.acs_url:
                reason = "recipient"
                continue
            if data.get("InResponseTo") != request_id:
                reason = "in_response_to"
                continue
            _check_window(data, require_end=True)
            return
        raise SSOError(reason)

    @staticmethod
    def _attributes(assertion: Any) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {}
        for attr in assertion.iter(_q(NS_SAML, "Attribute")):
            key = attr.get("Name") or ""
            for value in attr.findall(_q(NS_SAML, "AttributeValue")):
                if len(value) or value.text is None:
                    continue
                out.setdefault(key, []).append(value.text.strip())
        return out

    def _shared_store(self) -> Any:
        if self._settings.store_backend != "postgres":
            return None
        from ontology.store.db import Store

        return Store.for_settings(self._settings)

    def _remember(self, assertion_id: str, end: datetime) -> None:
        """Remember an assertion id until it expires; a second use is refused."""
        if not assertion_id or len(assertion_id) > ID_MAX:
            raise SSOError("malformed")
        now = _now()
        store = self._shared_store()
        if store is not None:  # shared mode: every node refuses a replay of any node's login
            expires = (end + LEEWAY).timestamp()
            if not store.remember_token(f"saml:{assertion_id}", expires):
                raise SSOError("replay")
            return
        with self._lock:
            for key in [k for k, v in self._seen.items() if v + LEEWAY < now]:
                del self._seen[key]
            if assertion_id in self._seen:
                raise SSOError("replay")
            self._seen[assertion_id] = end
