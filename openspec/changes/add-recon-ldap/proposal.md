# LDAP connector

## Why

Roadmap item 4.5, part 2 (step 10 of phase 4). Cairn must know the people
and teams of the directory, and who is in which team, without typing them.
Decisions in
[ADR 0040](../../../docs/adr/0040-reconciliation-ldap-connector.md). The
owner approved the library `ldap3` and the answer to question 7 on
2026-12-10.

## What changes

- `cairn.recon.ldap`: the connector `ldap`, registered in
  `CONNECTOR_MODULES`. `ldaps://` or StartTLS with TLS checked, bind
  password by its secret name, paged searches, no referral followed.
- Record types `person`, `team` and `membership`, keyed by `entryUUID` or
  `objectGUID`, sent to the party module through `party.sync_parties`.
- New runtime dependency `ldap3` (LGPL-3.0, owner approved) and its
  dependency `pyasn1`, in `pyproject.toml`, `uv.lock`,
  `ci/requirements.txt`, `deploy/requirements.txt` and
  `docs/dependencies.md`.
- `docs/connectors.md`: a section on the LDAP connector.

## Out of scope

- A migration, new API endpoints or screens.
- Nested groups, computers of the directory.
