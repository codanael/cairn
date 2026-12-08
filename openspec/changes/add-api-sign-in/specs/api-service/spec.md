# Delta for api-service

## ADDED Requirements

### Requirement: Bearer tokens open the API

With `CAIRN_AUTH_MODE=oidc`, every endpoint except `/healthz`, `/readyz`, `/config` and the web UI files SHALL need
a bearer access token of the configured Keycloak realm, checked by the API itself with no call to Keycloak per
request. `GET /me` SHALL give the subject, preferred username, name, roles and auth mode of the caller.

#### Scenario: AC1 valid token and /me

- **WHEN** a client calls `GET /me` with a valid token several times
- **THEN** it gets 200 with its subject, preferred username, name and Cairn roles (realm roles and client roles of
  Cairn's clients, other roles dropped), and the issuer is called only once for its keys

### Requirement: Token rules

The API SHALL refuse with 401 and `WWW-Authenticate: Bearer` a missing token, a token whose `alg` is not RS256
(`none` and `HS*` included), a bad signature, a wrong `iss`, an `aud` without the audience (unless `azp` is the
audience), an expired or not yet valid token (30 s leeway), a token without `sub`, a Keycloak ID token, and a
malformed one. Keys under 2048 bits SHALL NOT be used. Tokens SHALL never be logged.

#### Scenario: AC2 refused tokens

- **WHEN** a client sends each of these tokens, or none
- **THEN** it gets 401 with a Bearer challenge, and the logs hold the reason but no token

### Requirement: Key rotation

The keys SHALL come from the `jwks_uri` of the issuer's discovery document, whose `issuer` must match. They SHALL be
cached and fetched again on an unknown key id, at most once every 30 seconds. When the issuer cannot be reached the
known keys stay in use; with no key at all the API SHALL answer 503.

#### Scenario: AC3 unknown key id

- **WHEN** Keycloak rotates its key, and then tokens with made-up key ids arrive
- **THEN** the token with the new key is accepted after one refresh, and the made-up ones are refused without new
  calls to the issuer until 30 seconds have passed

### Requirement: Roles

Any signed-in user SHALL read. A write (any method but GET, HEAD, OPTIONS) SHALL need `admin`, `importer` or
`product-owner`, else 403. Machine clients SHALL get roles the same way. The server span SHALL carry the subject as
`enduser.id` and no name or email.

#### Scenario: AC4 a reader cannot write

- **WHEN** a user with only `risk-manager`, `rssi` or `it-manager`, or no role, creates, changes or deletes a CI or a
  relationship, imports a CSV file, or runs or turns off a schedule
- **THEN** the API answers 403, and every data route is behind the authentication dependency

### Requirement: Public client configuration and open mode

`GET /config` SHALL answer without a token with the auth mode, the issuer and the UI client id. With
`CAIRN_AUTH_MODE=open`, no token SHALL be needed and the API SHALL log a warning at start.

#### Scenario: AC5 /config and open mode

- **WHEN** a client calls `/config`, and when the app runs in `open` mode
- **THEN** `/config` gives the mode, issuer and client id, and in `open` mode `/me` answers without a token and a
  warning is logged

### Requirement: Explicit auth mode

The server entry point SHALL refuse to start unless `CAIRN_AUTH_MODE` is `oidc` or `open`; `oidc` SHALL need
`CAIRN_OIDC_ISSUER` (https, or http on loopback) and `CAIRN_OIDC_AUDIENCE`. The Helm chart SHALL set the mode, and
keep `open` by default until the deploy environment has a Keycloak URL.

#### Scenario: AC6 configuration

- **WHEN** the server starts without `CAIRN_AUTH_MODE`, or with `oidc` and no issuer or audience
- **THEN** it exits with an error that names the variable; the chart has `auth.mode: open`, issuer, audience and
  client id values

### Requirement: Actor and origin of a change

A change set SHALL record the actor and, when signed in, the token's subject (`actor_subject`). With sign-in on, the
actor SHALL be the token's preferred username (or the client id of a machine), never `X-Actor`. A change set SHALL
record its `origin`: `ui` when the client sends `X-Cairn-Origin: ui`, `csv` for CSV imports, `api` otherwise; the
database SHALL also allow `sync` and `job` and refuse other values or none. Schedule changes and runs SHALL record
the signed-in actor.

#### Scenario: AC7 actor and origin recorded

- **WHEN** a signed-in user creates a CI from the UI, changes it through the API and imports a CSV file
- **THEN** the change sets hold the user, the subject and the origins `ui`, `api`, `csv`, the history shows them,
  and a jobs run or switch records the user

### Requirement: Contract

The OpenAPI document SHALL describe the bearer security scheme on every protected operation, with 401, 403 and 503
answers, and the UI client SHALL be regenerated from it.

#### Scenario: AC8 contract

- **WHEN** the OpenAPI document is generated
- **THEN** it equals the committed `openapi.json`, which has the `bearer` scheme
