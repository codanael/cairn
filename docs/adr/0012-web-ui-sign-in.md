# ADR 0012: How the web UI signs in

- Status: proposed
- Date: 2026-12-08

## Context

[ADR 0007](0007-authentication.md) chose the authorization code flow with
PKCE for the Angular UI, and [ADR 0011](0011-bearer-token-checks.md) made the
API check bearer tokens. Roadmap item 1.2 builds the UI side. Three questions
are left: which code runs the flow, where the tokens live, and what the UI
does when the API refuses a token.

| Option | For | Against |
|---|---|---|
| Our own code (chosen) | No new npm dependency (ADR 0004). About 300 lines: PKCE with WebCrypto, one redirect, two token requests, a timer. Easy to read and test. | Security code of our own. The risky parts are known and tested (state, nonce, verifier, redirect paths). |
| `keycloak-js` | Made by Keycloak. | Ties the UI to Keycloak's own API and its iframe checks; a new dependency for a small flow. |
| `angular-oauth2-oidc` / `oidc-client-ts` | Full OIDC clients. | New dependencies with much more code than we use; their release pace must follow Angular's. |

## Decision

- **Hand-written flow** in `ui/src/app/oidc.ts` (pure functions) and
  `ui/src/app/auth.ts` (the service). `GET /config` gives the mode, the
  issuer and the client id. The endpoints come from the issuer's discovery
  document; its `issuer` must be ours and every endpoint on the issuer's
  scheme, host and port, like the API's rule for `jwks_uri`.
- **PKCE S256 with WebCrypto**, a random `state` and `nonce` (32 bytes from
  `crypto.getRandomValues`). The callback must bring back our `state`, and
  `iss` when present (RFC 9207). The ID token's issuer, audience and nonce
  are checked. Its signature is not: it comes straight from the issuer's
  token endpoint over TLS (OIDC Core 3.1.3.7, rule 6). The API checks every
  access token itself.
- **Tokens in memory only.** No localStorage, no cookie. The session storage
  holds only the sign-in in progress (verifier, state, nonce, page to return
  to) during the redirect, and it is removed on return. A reload signs in
  again; Keycloak's own session makes this a quick redirect with no prompt.
- **Refresh** with the refresh token 30 seconds before the access token
  expires (at half its life for short tokens), and before an API call if the
  timer was late (a sleeping tab). A failed refresh signs in again.
- **401 from the API** starts a new sign-in and comes back to the same
  page. If the API refuses again within 60 seconds of such a sign-in, the UI
  shows an error instead, so a wrong setting cannot cause a redirect loop.
- **Sign-out** forgets the tokens and calls the issuer's
  `end_session_endpoint` with `id_token_hint` and
  `post_logout_redirect_uri` (`/ui/signed-out`), which offers to sign in
  again.
- **Interceptor**: the bearer token is added by an interceptor of the
  generated API client, in `api.service.ts`, the one place that calls the
  API. Calls to the issuer use Angular's `HttpClient`.
- The UI hides write actions from users without a writer role and shows a
  plain page to users with no role. The API still decides (ADR 0011).

## Consequences

- No new dependency.
- The Keycloak client of the UI must be public, with "Standard flow" and
  PKCE S256, valid redirect URI `https://<cairn>/ui/signed-in`, valid
  post-logout redirect URI `https://<cairn>/ui/signed-out`, and Web origins
  set to Cairn's origin (the browser calls the token endpoint across
  origins).
- Cairn sends no Content-Security-Policy today. A future CSP must allow
  `connect-src` to the issuer's origin; `tests/test_ui_sign_in.py` checks it.
- Each reload or new tab signs in again (no token survives the page).
