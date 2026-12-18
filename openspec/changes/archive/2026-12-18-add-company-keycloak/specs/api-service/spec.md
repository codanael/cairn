# Delta for api-service

## ADDED Requirements

### Requirement: Deploy with an existing Keycloak

The OpenShift deploy script SHALL use an existing Keycloak when `CAIRN_OIDC_ISSUER` is set: it SHALL deploy no
Keycloak and no Keycloak database, check that the discovery document names exactly that issuer, and pass the
issuer, the audience (`CAIRN_OIDC_AUDIENCE`, required), the web client (`CAIRN_OIDC_CLIENT_ID`) and the ConfigMap of
authorities (`CAIRN_OIDC_CA_CONFIGMAP`) to the chart. A missing or contradictory setting SHALL stop it with a message
that names the setting. The chart SHALL give the API pod the authorities of `auth.caBundle` as `SSL_CERT_FILE`, only
when set, and TLS SHALL always be checked.

#### Scenario: AC1 contradictory settings

- **WHEN** the issuer is set without an audience, or with `CAIRN_SIGN_IN=off`, or an audience is set without an issuer
- **THEN** the script exits with an error that names the setting, before any deploy

#### Scenario: AC2 authorities for the issuer

- **WHEN** `auth.caBundle.configMap` is set
- **THEN** the API pod mounts it and has `SSL_CERT_FILE`; the worker does not; by default neither has it
