# ADR 0011: How the API checks bearer tokens

- Status: proposed
- Date: 2026-12-08

## Context

[ADR 0007](0007-authentication.md) chose OIDC sign-in with Keycloak: the API
checks each bearer token itself against the realm's keys, with no call to
Keycloak per request. Roadmap item 1.1 builds this. Two questions are left:
which code checks the signature, and the exact rules for a token. A third
question comes from the code base: the existing tests start the app without
a token, and test files cannot change.

Options for the signature check:

| Option | For | Against |
|---|---|---|
| Our own RS256 check with the standard library (chosen) | No new dependency (ADR 0004). About 60 lines: `pow(signature, e, n)`, then compare the whole expected PKCS#1 v1.5 block in constant time. We accept only one algorithm, so we need nothing else. | Crypto code of our own. It is small, and the risky parts are known (see the rules below), but it is ours to review. |
| PyJWT with `cryptography` | Widely used, many algorithms. | Two new runtime dependencies, one of them a large compiled library with frequent CVEs, for one function. |
| joserfc / python-jose / authlib | Full JOSE support. | Same, with more code and more history of algorithm confusion bugs. |

## Decision

- **Standard library only.** `cairn.auth.tokens` checks RS256 (RSASSA-PKCS1-v1_5
  with SHA-256). It rebuilds the full expected block
  `00 01 FF..FF 00 DigestInfo(SHA-256) hash` and compares it with the
  recovered block using `hmac.compare_digest`. It never parses the
  recovered block, so the known "lax padding parser" forgeries do not apply.
  Keys must have 2048 to 8192 bits and an odd exponent of at most 32 bits.
- **Token rules.** A token is refused (401, `WWW-Authenticate: Bearer`) when:
  - the header `alg` is not `RS256` (so `none` and `HS256` are refused), the
    header has no `kid`, or has a `crit` field;
  - the signature does not match the realm key with that `kid`;
  - `iss` is not exactly the configured issuer;
  - neither `aud` contains the configured audience nor `azp` equals it;
  - `exp` is missing or past, `nbf` or `iat` is in the future, with 30
    seconds of leeway;
  - `sub` is missing, or Keycloak's `typ` claim is missing or not `Bearer`
    (case ignored; ID and refresh tokens do not open the API);
  - it is longer than 16 KiB, is not three base64url parts, or its JSON has
    duplicate keys or `NaN` / `Infinity` (not valid JSON).
- **Keys.** The JWKS URL comes from the issuer's discovery document, whose
  `issuer` must equal ours, and it must have the same scheme, host and port
  as the issuer, so a changed discovery document cannot send Cairn to
  another server.
  Keys are kept in memory, fetched on the first
  token, again on an unknown `kid` or after one hour, at most once every 30
  seconds. If a fetch fails, the known keys stay in use; with no key at all
  the API answers 503. Fetches use `urllib` with a 5 second timeout, no
  redirects, https only (http only on the loopback address, for tests). An
  internal CA is given with the standard `SSL_CERT_FILE` variable.
- **Roles.** From `realm_access.roles` and `resource_access.<client>.roles`
  for Cairn's own clients (the audience and the UI client id), keeping only
  Cairn's roles. Until item 1.3, reads need one of the six roles of
  [ADR 0007](0007-authentication.md) (`product-owner`, `risk-manager`,
  `rssi`, `it-manager`, `admin`, `importer`), else 403: a user of the
  company realm with no Cairn role reads nothing. `GET /me` needs no role, so
  the web UI can tell such a user that they have no access. Writes (any
  method but GET, HEAD and OPTIONS) need `admin`, `importer` or
  `product-owner`, else 403. Machine clients (client credentials) follow the
  same rules. A token is a machine's when it has a `client_id` claim or its
  preferred username starts with `service-account-` (Keycloak's rules).
- **Actor name.** The preferred username; without one, the client id
  (`azp`) for a machine and the subject for a person. `azp` is never the
  actor of a person: it names the web UI, the same for every user.
- **Actor and origin.** A change set stores the token's preferred username
  as `actor` and its subject as `actor_subject`, and an `origin`: `ui`
  (header `X-Cairn-Origin: ui`), `api` (default), `csv` (CSV imports), `sync`
  or `job` (for later items). With sign-in on, `X-Actor` is ignored.
- **Modes.** `CAIRN_AUTH_MODE` is `oidc` or `open`. The server entry point
  (`cairn.main`, used by the image) refuses to start without it, and `oidc`
  needs `CAIRN_OIDC_ISSUER` and `CAIRN_OIDC_AUDIENCE`. `open` logs a warning
  at every start. `Settings(...)` built in code, and `Settings.from_env()`
  without `require_auth_mode`, default to `open`: the existing tests (which
  cannot change) build the app that way, and the migrate command and the
  worker serve no HTTP. The Helm chart has no default mode (`auth.mode: ""`
  is refused by `required`), so every install chooses.
- **Telemetry.** The server span gets `enduser.id` (the subject) only. Tokens,
  names and emails are never logged; a refused token logs only the reason.

## Consequences

- No new dependency. The token code has its own tests, including forged
  tokens, `alg: none`, wrong padding and weak keys.
- Keycloak needs an audience mapper so that access tokens name Cairn's client
  in `aud`, or tokens must be issued to Cairn's client itself (`azp`).
- A new signing key is accepted at most 30 seconds after the previous fetch.
  Keycloak publishes a new key before it uses it, so this is rarely seen.
- Until the deploy environment has a Keycloak URL, its deploy script passes
  `auth.mode=open`, and the API says so in its logs.
- Adding an algorithm (for example ES256) needs a change to this ADR.
