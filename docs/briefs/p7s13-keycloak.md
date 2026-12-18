# Brief p7s13 (part 3): deploy with an existing Keycloak

Plan: [phase7-steps-11-15.md](../design/phase7-steps-11-15.md), row p7s13 ("Company Keycloak in the deploy script").
Follows ADR 0007, ADR 0011 and ADR 0016.

## Goal

An installer who has a company Keycloak can deploy Cairn against it with
settings only. No address, realm or group name of any company is in the code.

## To build

- Deploy script: `CAIRN_OIDC_ISSUER`, `CAIRN_OIDC_AUDIENCE`,
  `CAIRN_OIDC_CLIENT_ID`, `CAIRN_OIDC_CA_CONFIGMAP`. With an issuer, no
  Keycloak image, database or release is deployed, and none is deleted. The
  discovery document must name exactly this issuer. A missing or
  contradictory setting stops the script with a clear message.
- Chart: `auth.caBundle` (off by default) gives the API the authorities of
  the issuer through `SSL_CERT_FILE`. TLS is always checked.
- `deploy/README.md`: the settings and a checklist for the Keycloak
  administrator, taken from `cairn-realm.json` and `roles_of`.

## Not in this step

Company group names, mapping groups inside Cairn, a check with a real token
(the script has no client of that Keycloak), changes to `.github/`, `ci/` or
the `Makefile` (the workflow does not pass these settings; a deploy by hand
sets them).

## Checks to add

- Script runs with bad settings and stops with the right message.
- Static checks that the own-Keycloak parts are skipped and the values reach
  the chart.
- Chart render: the CA reaches the API pod only, and nothing by default.

## Done when

The new tests, the chart tests, ruff, mypy and the Markdown lint pass. An
openspec change is written and archived.
