# Phase 7, step 13 (part 3): deploy with an existing Keycloak

## Why

A company runs its own Keycloak. The deploy script must use it, with no company detail in the code.

## What changes

- The OpenShift deploy script takes `CAIRN_OIDC_ISSUER`, `CAIRN_OIDC_AUDIENCE`, `CAIRN_OIDC_CLIENT_ID` and `CAIRN_OIDC_CA_CONFIGMAP`.
- The chart has `auth.caBundle`, off by default, for the authorities of the issuer (API only).
- `deploy/README.md` lists the settings and a checklist for the Keycloak administrator.

## Out of scope

A check with a real token, mapping of company groups in Cairn.
