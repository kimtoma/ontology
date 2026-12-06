# Task 4 report: SAML 2.0 provider

## Built
- `pyproject.toml` / `uv.lock`: `signxml>=4.0` (resolved 5.4.0, pure Python, no xmlsec) and `lxml>=5` direct. `uv.lock` diff is additions only (signxml package + two dependency lines); no other version changed.
- `ontology/web/saml.py`: IdP metadata parser (`load_idp_metadata`, `SamlConfigError`), `SAMLProvider` (`begin`, `complete`, `sp_metadata`).
- `ontology/web/sso.py`: `make_provider` returns the SAML provider; an unusable metadata file logs one error and yields no provider (`start` answers 503 `sso_unavailable`, `me.sso.enabled` false; fail closed).
- `ontology/web/auth.py`: `POST /api/auth/sso/acs`, `GET /api/auth/sso/metadata`; the callback body became the shared `sso_finish_flow` (OIDC callback and ACS both use it). `callback` is OIDC-only, `acs`/`metadata` SAML-only (other mode -> 404 `sso_off`). Binding cookie helpers take `cross_site`.
- `ontology/web/api.py`: cross-origin exemption, exact path `/api/auth/sso/acs` + POST + `sso_mode == "saml"` only; Host check untouched.
- `ontology/doctor.py`: `sso` check for SAML (metadata readable; expired signing certificate -> WARN).
- Docs: README en+ko (settings rows + SAML section), `docs/ARCHITECTURE.md`, `.env.example`, `auth.py` route docstring.
- `tests/test_sso_saml.py` (77 tests; the test is the IdP).

## Browser binding decision (as instructed)
The SAML flow sets the binding cookie `SameSite=None; Secure; HttpOnly`, 10 min (only this nonce cookie; the session cookie stays Strict), and the ACS REQUIRES it, in addition to `InResponseTo` and the single-use state. `Secure` is forced even when the request is plain http (localhost). SSO settings already refuse an `ONTOLOGY_PUBLIC_URL` that is http on a non-local host (verified in `config._sso_settings`), so no SAML there. Tests: no cookie, and another flow's cookie, are refused (`binding`); a valid response for flow A with state B is refused (`in_response_to`). Note: Safari may not store a Secure cookie on http://localhost (demo caveat, documented); https is fine everywhere.

## How the signed element is selected
1. Parse hardened (`resolve_entities=False, no_network=True, load_dtd=False, dtd_validation=False`, no huge_tree); refuse `<!DOCTYPE`/`<!ENTITY` in the bytes, docinfo DTDs and entity nodes; 256 KiB decoded limit (base64 length checked before decoding; form body capped at 400 KiB); root must be `samlp:Response`; any `EncryptedAssertion` anywhere -> `encrypted_assertion`.
2. If the Response has exactly one direct-child `ds:Signature`: verify the Response; the element signxml returns must be the Response (same tag and ID); it must hold exactly one `Assertion`, and no other assertion anywhere inside. Two direct signatures -> refuse. A failing Response signature never falls back to the assertion.
3. Else: exactly one `Assertion` in the whole document (direct child, no nested), carrying exactly one direct-child signature; verify that assertion alone; use only what signxml returns.
4. Before handing to signxml the element is re-parsed into its own tree and refused if the ID is not unique in it (duplicate-ID wrapping) or it contains any comment/PI (`xml_comment`, the `user@a.com<!---->.evil.com` case: c14n drops comments so the signature would still verify).
5. Unsigned Response attributes (Destination, InResponseTo, Status, Issuer) are read only to refuse more, never to allow; when the Response is signed they are required and checked from the signed element.

## signxml configuration
`XMLVerifier().verify(subtree, x509_cert=<each metadata cert in turn>, expect_config=SignatureConfiguration(require_x509=True, location="./", expect_references=1, signature_methods={RSA_SHA256/384/512, ECDSA_SHA256/384/512}, digest_algorithms={SHA256/384/512}), id_attribute="ID")`. SHA-1, HMAC, DSA, ML-DSA, MGF1 variants are out. After verification: `SignedInfo/CanonicalizationMethod` must be exclusive C14N (signxml has no switch for it, so checked from `signature_xml`); the certificate embedded in the message is ignored for trust, and an embedded certificate that differs from the metadata certificate that verified is refused (stricter reading). signxml's own certificate validity-period check applies to the metadata certificate (an expired metadata cert verifies nothing; doctor warns). signxml logs the canonicalised assertion at DEBUG, so the `signxml` logger is pinned to WARNING.

## Data checks (from the signed element)
Assertion `Version 2.0`; `Issuer` = metadata entityID (also on a signed Response if present); `Conditions` required with `NotOnOrAfter` (60 s leeway, `NotBefore` optional), at least one `AudienceRestriction`, every restriction must list the entity id, unknown conditions refused (`OneTimeUse`, `ProxyRestriction` tolerated); a bearer `SubjectConfirmationData` with `Recipient` = ACS URL, `InResponseTo` = the stored request id (required, also single-use via the state), and its own time window; signed Response: `Destination` = ACS (required), `InResponseTo` required, Status Success. NameID: no child nodes, <= 255 chars, transient format refused. Email from an emailAddress NameID, else attribute `email`/`mail`/claim URI/OID (several different values refused). `email_verified=True` only because the assertion is signed. Assertion ids are remembered in memory until they expire (second use -> `replay`; per process, the single-use state is the persistent guard).

Audit reasons added: `unsigned`, `signature`, `xml_comment`, `assertion_count`, `encrypted_assertion`, `doctype`, `malformed`, `too_large`, `destination`, `in_response_to`, `status`, `issuer`, `recipient`, `audience`, `condition`, `conditions`, `expired`, `not_yet_valid`, `name_id`, `no_email`, `replay` (plus the OIDC ones that apply: `state`, `binding`, `state_data`, `no_account`, `disabled`, ...).

## Refused by design (say so)
- Encrypted assertions: the IdP must send signed, unencrypted assertions over TLS.
- Unsigned responses/assertions, SHA-1, inclusive C14N, XML comments/PIs in the signed element, transient NameID, IdP-initiated sign-in (no stored request id), HTTP-Redirect IdP URLs that are not https (http only on localhost).
- Cross-site POST to the ACS is accepted only in SAML mode; in off/OIDC mode a cross-site ACS POST still gets the generic 403 `cross_origin`, and a same-origin one 404 `sso_off`.

## Gaps / notes
- Settings validation does not read the metadata file (startup log + doctor do; the provider loads it once at startup: a changed file needs a restart).
- Single-logout, signed AuthnRequests, multiple IdPs, attribute-to-clearance mapping: not built.
- UI login button/error text for SAML is Task 5 (same `?error=sso` code).
- Refusal tests were written before the implementation (collection failed on the missing module = red), then run green together; individual tests were not each observed red.

## Verification
Final complete run (after the last edit): ruff check and format clean, `pytest -q` 2751 passed, 75 skipped (baseline 2674/75).
