# Delta for web-ui

## ADDED Requirements

### Requirement: Sign-in with the code flow and PKCE

The UI SHALL read `GET /config` at start. With `auth_mode` `oidc` it SHALL read the issuer's discovery document
(its `issuer` must be the configured one and its endpoints on the issuer's scheme, host and port), and sign in with
the authorization code flow and PKCE: S256 challenge made with WebCrypto, random `state` and `nonce`. The callback
page `/ui/signed-in` SHALL accept only our `state` (and our `iss` when given), change the code for tokens with the
verifier, check the ID token's issuer, audience and nonce, and open the page the user asked for. The API SHALL serve
`/ui/signed-in` and `/ui/signed-out` like any other UI page, without a token. No sign-in library SHALL be added.

#### Scenario: AC1 sign in

- **WHEN** a user opens a page of the UI with sign-in on
- **THEN** the browser goes to the issuer with `code_challenge_method=S256`, a state and a nonce, comes back to
  `/ui/signed-in`, the code is changed for tokens with the verifier, and the page asked for opens; a callback with
  another state is refused and no token is asked for

### Requirement: Tokens in memory

The UI SHALL keep tokens in memory only: never in localStorage or cookies. The session storage SHALL hold only the
sign-in in progress (verifier, state, nonce, page to return to) during the redirect, removed on return.

#### Scenario: AC2 nothing stored

- **WHEN** a user has signed in
- **THEN** the local storage and the session storage of the UI are empty

### Requirement: Refresh

The UI SHALL refresh the access token with the refresh token 30 seconds before it expires, or at half its life
when it lives less than a minute, and before an API call when the token is about to expire. Calls at the same time
SHALL share one refresh. A failed refresh SHALL start the sign-in again.

#### Scenario: AC3 refresh

- **WHEN** the access token is about to expire
- **THEN** the UI gets a new one with the refresh token and the next API calls send the new one

### Requirement: Bearer token and 401

Every API call SHALL send `Authorization: Bearer <access token>`, added by an interceptor of the API client in the
API service. A 401 SHALL start the sign-in again and come back to the same page; a second 401 within 60 seconds of
such a sign-in SHALL show an error, not a new redirect.

#### Scenario: AC4 401 signs in again

- **WHEN** the API answers 401 to a call of the UI
- **THEN** the UI signs in again and the page opens with the new token, and a 401 right after that shows an error

### Requirement: Who is signed in, and sign-out

With sign-in on, the header SHALL show the user's name (else username) and Cairn roles from `GET /me`, and a "Sign
out" action. Sign-out SHALL forget the tokens and send the browser to the issuer's `end_session_endpoint` with
`id_token_hint`, `post_logout_redirect_uri` (`/ui/signed-out`) and `client_id`. `/ui/signed-out` SHALL say "You
are signed out" and offer to sign in again, without signing in by itself.

#### Scenario: AC5 sign out

- **WHEN** a signed-in user clicks "Sign out"
- **THEN** the issuer gets the ID token and the signed-out page, and the UI shows "You are signed out" and a "Sign
  in" button

### Requirement: No role

A signed-in user whose `GET /me` has no role SHALL see only a plain page "You have no role in Cairn" that tells
them to ask a Cairn administrator, with no navigation, and "Sign out".

#### Scenario: AC6 no role

- **WHEN** a user with none of Cairn's roles signs in
- **THEN** the page "You have no role in Cairn" shows, and no data page

### Requirement: Writes by role

With sign-in on, the change forms SHALL NOT ask for a name (the API takes it from the token). Users without
`admin`, `importer` or `product-owner` SHALL NOT see the write actions (new item, CSV import, edit, delete, add or
remove a relationship, run or turn a schedule on or off), and the write pages SHALL send them to the list. With
sign-in off, everything SHALL stay as before.

#### Scenario: AC7 reader and writer

- **WHEN** a user with only `risk-manager` opens the list, a CI and the Jobs page, and a product owner creates a CI
- **THEN** the reader sees no write action, and the product owner's CI shows their username in the history, with
  origin `ui` and their subject in the change set

## MODIFIED Requirements

### Requirement: Create and edit configuration items

`/ui/cis/new` SHALL create a CI: class (concrete classes only), name, lifecycle, and one field per attribute of the
class with a control that fits its type. `/ui/cis/{id}/edit` SHALL change the name, lifecycle and attributes, send
only what changed, and send the version it read. Each change SHALL ask for a reason and a ticket, both optional.
With sign-in off it SHALL also ask for the person's name (optional, remembered in the browser); with sign-in on the
name comes from the token and is not asked. Adding or removing a relationship and deleting a CI ask for the same.

#### Scenario: AC14 create

- **WHEN** a user fills the form of a new CI and saves
- **THEN** the CI is created with its attributes and its page opens

#### Scenario: AC15 field errors

- **WHEN** a field has a value of the wrong type, or the name is empty
- **THEN** the field says what is wrong and nothing is sent

#### Scenario: AC16 someone else changed the item

- **WHEN** the CI changed since the edit form was opened
- **THEN** the API answers 409, nothing is overwritten and the form says so
