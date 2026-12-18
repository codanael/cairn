# ADR 0040: Reconciliation: the LDAP connector

- Status: proposed
- Date: 2026-12-10

## Context

Step 10 of phase 4 (roadmap 4.5, part 2). Cairn must know the people and
teams of the directory (OpenLDAP or Active Directory), who leads whom and
who is in which team, without typing them. The toolkit and the sync of
people (ADR 0035) are done: a connector only reads the directory and yields
records of the types `person`, `team` and `membership`.

The owner approved on 2026-12-10 (design question 6) the library `ldap3`
(LGPL-3.0, pure Python, with a mock server for tests), and (question 7)
that the LDAP source keeps the `importer` role.

## Decision

- **Library `ldap3`.** Pure Python, so the image needs no C library. Its
  mock server (`MOCK_SYNC`) is the test directory: a real bind with a
  password and real paged searches, with no server to run.
- **One source per directory.** Three record types, all sent in full. The
  key is the `entryUUID` (OpenLDAP and most directories) or the
  `objectGUID` (Active Directory), as a UUID in lower case: it does not
  change when an entry is renamed or moved. An entry without it is left
  out. A membership is keyed `<team key>/<person key>`.
- **Records use the party field names** (ADR 0035): `name`, `username`,
  `email`, `manager` (the key of the manager's record, from the DN of the
  attribute `manager`), and for owner rules `department` and `ou` (the
  organizational units of the DN, from the top down: `health/nurses`). A
  disabled Active Directory account gives `active: false`. Attribute names
  have defaults per `directory_type` and can be changed in the settings.
  No mapping: the connector's default mapping is empty.
- **Memberships** come from the attributes `member` and `uniqueMember`
  (DNs) and `memberUid` (user names) of the groups. A member that is not a
  person of the people filter (a nested group, an entry outside the filter)
  is left out: nested groups are not expanded. A disabled Active Directory
  account is left out too (owner, 2026-12-18): the party module never creates
  a person who was never active, so each run refused that membership.
- **Secure connection.** `ldaps://`, or `ldap://` with StartTLS (on by
  default). TLS is always checked by the standard library (the CA file of
  `ca_file`, else the CA certificates of the system, and the host name),
  not by the copy of `match_hostname` in ldap3. There is no setting to turn
  the check off. Plain LDAP is only accepted to a loopback address (tests).
  Referrals are never followed, so the password goes only to the host of
  `url`. The bind password is the secret of the source (by its name).
- **Paged searches** (RFC 2696, `page_size`, default 500) and ldap3's range
  retrieval of large groups in Active Directory. People and teams are read
  before the first record is sent: a failing search aborts the run.
- **No personal data out.** The connector logs counts only. An error names
  the step and the LDAP result (`invalidCredentials`), never a DN, a name
  or a value; the job shows the kind of error only (ADR 0035). Names and
  addresses are only in the raw records and the party tables, which the
  rights of Cairn protect.
- **Question 7.** The source keeps the `importer` role. With the check of
  writes on, a change of the members of a team that holds a grant is an
  error of its record; an administrator applies it by hand. This is
  `party.sync_parties` of migration 0040 (no new code here).

## Consequences

- No migration and no new endpoint: `source.connector` already allows
  `ldap`, and records of people go through `party.sync_parties`.
- A new runtime dependency with a copyleft licence (LGPL-3.0, like
  psycopg): used as a library, unmodified.
- Computers of the directory can come later as items of the same source.
- A manager who is not in the people filter is not set.
- Undo: delete the module `cairn.recon.ldap` and its entry in
  `CONNECTOR_MODULES`, and remove `ldap3` from `pyproject.toml`. Sources of
  this connector then fail with "this worker has no connector named ldap".
  People and teams written by syncs stay, with their history.
