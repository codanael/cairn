# Tasks

- [x] PKCE, state, nonce, discovery and token checks in `oidc.ts` (AC1, `ui/src/app/oidc.spec.ts`)
- [x] Auth service: start, callback, tokens in memory, refresh, 401, sign-out (AC1 to AC5, `ui/src/app/auth.spec.ts`)
- [x] Bearer interceptor in `api.service.ts` (AC4, `ui/src/app/auth.spec.ts`, `tests/test_ui_sign_in.py`)
- [x] Header, no-role, signed-out and error pages; write actions by role (AC5 to AC7, `ui/src/app/sign-in-ui.spec.ts`)
- [x] Callback pages served by the API, CSP rule, no token in localStorage, no new package (AC1, AC2,
  `tests/test_ui_sign_in.py`)
- [x] End-to-end tests with a stub issuer on another origin (CORS) (AC1 to AC7, `tests/test_e2e_sign_in.py`)
- [x] ADR 0012
