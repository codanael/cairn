# Web UI sign-in

## Why

Roadmap item 1.2 (phase 1, sign-in and roles). Item 1.1 made the API check
bearer tokens from Keycloak, but the web UI still asks each person to type a
name, and it cannot call the API when sign-in is on. The UI must sign in with
the code flow and PKCE ([ADR 0007](../../../docs/adr/0007-authentication.md))
and replace the typed name. [ADR 0012](../../../docs/adr/0012-web-ui-sign-in.md)
records how.

## What changes

- The UI reads `GET /config` at start. In `open` mode nothing changes: each
  change asks for a name (`X-Actor`).
- In `oidc` mode the UI signs in with the authorization code flow and PKCE
  (S256, WebCrypto, random state and nonce), hand-written, with no new npm
  package. Tokens stay in memory; the session storage holds only the sign-in
  in progress during the redirect. The token is refreshed before it expires
  and sent as `Authorization: Bearer` by an interceptor of the API client. A
  401 starts the sign-in again, without a loop.
- The header shows the user's name and roles from `GET /me`, and "Sign out"
  (the issuer's end-session endpoint). New pages: `/ui/signed-in` (the
  callback), `/ui/signed-out`, and "You have no role in Cairn" for a user
  with no role.
- The change forms no longer ask for a name in `oidc` mode. Write actions are
  hidden from users without `admin`, `importer` or `product-owner`, and the
  write pages send them to the list.
- Tests: Angular unit tests, `tests/test_ui_sign_in.py`, and
  `tests/test_e2e_sign_in.py`, with a stub OIDC issuer on a second port of
  127.0.0.1 (another origin, called with CORS); the e2e browser may reach
  only the app and that issuer.

## Out of scope

Rights per class and action (1.3), a Content-Security-Policy (Cairn has none
yet; ADR 0012 says what a future one needs), silent sign-in in an iframe,
keeping the sign-in across reloads, and a Keycloak for the deploy
environment.
