# API sign-in and roles

## Why

Roadmap item 1.1 (phase 1, sign-in and roles). Until now the API trusts the
name a caller declares in `X-Actor`, and anyone who reaches it may change
everything. [ADR 0007](../../../docs/adr/0007-authentication.md) chose OIDC
with Keycloak; [ADR 0011](../../../docs/adr/0011-bearer-token-checks.md)
gives the token rules and checks RS256 with the standard library (no new
dependency).

## What changes

- One FastAPI dependency authenticates every request except the probes,
  `GET /config` and the web UI files. It checks the bearer token against the
  realm's keys (cached, refreshed on an unknown key id with a rate limit),
  maps Keycloak roles, and refuses writes without `admin`, `importer` or
  `product-owner` (403).
- `GET /me` (who am I) and `GET /config` (public: issuer, client id and mode
  for the UI).
- Migration 0010: change sets record `actor_subject` and `origin` (ui, api,
  csv, sync, job). With sign-in on, the actor comes from the token. Jobs
  writes (run now, on/off) record the actor too.
- `CAIRN_AUTH_MODE` (`oidc` or `open`), `CAIRN_OIDC_ISSUER`,
  `CAIRN_OIDC_AUDIENCE`, `CAIRN_OIDC_CLIENT_ID`. The server refuses to start
  without a mode; `open` logs a warning. Helm values `auth.*`, with no default
  mode; the OpenShift deploy script chooses `open` for now.
- OpenAPI: a bearer security scheme; `openapi.json` and the UI client are
  regenerated. The UI sends `X-Cairn-Origin: ui`.

## Out of scope

The UI sign-in with code flow and PKCE (item 1.2), rights per class and
action (1.3), a log of API calls (1.4), ownership rules (2.4), and a
Keycloak for the deploy environment (the owner has not given its URL).
