# ADR 0007: Sign-in with OIDC through Keycloak

- Status: accepted
- Date: 2026-11-30

## Context

Cairn's users are IT product owners, IT risk managers, the RSSI and IT
managers. They already have corporate (Active Directory) accounts. Cairn is
stateless (ADR 0002), so it cannot keep server-side sessions.

## Decision

- Users sign in through OpenID Connect with Keycloak as the identity
  provider; Keycloak federates Active Directory. Cairn never sees passwords.
- The Angular UI uses the authorization code flow with PKCE and sends the
  access token as a bearer token. Machine clients (import jobs, scripts)
  use the client credentials flow.
- The API validates every bearer token itself: signature against the
  realm's JWKS (cached, refreshed on unknown key id), issuer, audience and
  expiry. No session state, no call to Keycloak per request.
- Authorization is role-based, from Keycloak realm or client roles mapped
  to the personas: `product-owner`, `risk-manager`, `rssi`, `it-manager`,
  plus `admin` and `importer` for operators and jobs. A product owner may
  change only the applications they own; the other personas read
  everything. (Update: ADR 0066 adds the role `operator` for
  infrastructure engineers.)
- Authentication plugs in at one FastAPI dependency, so tests can replace
  it with fixed identities.
- Every change set records the token's subject and preferred username as
  the actor.

## Consequences

- Keycloak is an external dependency run outside Cairn's chart, like
  PostgreSQL.
- Local development and tests need a Keycloak (container) or a test issuer
  with its own signing key.
- Ownership of applications links to users through their Keycloak subject
  or AD identifier, recorded on the owner party.
