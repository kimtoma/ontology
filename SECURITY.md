# Security policy

## Scope

Ontology is a **local tool by default**: the service (port 7800) and the engine backend
(port 3101) bind to `127.0.0.1`, and with `ONTOLOGY_AUTH=off` (the default) they have **no
authentication**, so anyone who can reach the port can do everything. Do not expose them
in that mode. The service rejects requests with a non-local `Host` header or a cross-site
`Origin`, which guards against DNS rebinding and cross-site requests from a browser.

For several people, switch accounts on (`ONTOLOGY_AUTH=accounts`: sign-in, roles per
project, an audit log) and publish the service through a gateway on the same machine, as
documented in `docs/ARCHITECTURE.md` ("Public deployment behind a gateway"): set
`ONTOLOGY_PUBLIC_URL` to the https address, block `/v1`, `/ingest` and `/internal` at the
edge, and never forward `X-Ontology-Internal` or `X-Ontology-As`. The engine backend
(port 3101) is never exposed. Opt-in alternative: tailnet hostnames listed in
`ONTOLOGY_TAILSCALE_HOSTS` (forwarded by `tailscale serve` on the same machine) are
accepted only with Tailscale's `Tailscale-User-Login` identity header, optionally limited to
`ONTOLOGY_TAILSCALE_LOGINS`, and never for Funnel traffic (see the README section
"Remote access over Tailscale"). Public exposure with `tailscale funnel` is not supported.

Treat ingested documents as untrusted input. Ontology quotes document text inside
delimited prompt blocks, validates model output fail-closed, and escapes Markdown and HTML
in the OKF export. Anything that renders exported files as HTML must still sanitize them.

## Reporting a vulnerability

Please report vulnerabilities through
[GitHub issues](https://github.com/kimtoma/ontology/issues). If the report includes
details that should not be public yet, open an issue that only asks for a private contact
and leave the details out; a maintainer will follow up. Never include API keys or private
data in a report.

Fixes go to the `main` branch; there are no maintained release branches yet.
