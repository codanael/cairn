# Delta for reconciliation

## ADDED Requirements

### Requirement: The LDAP connector reads people and teams of a directory

The connector `ldap` SHALL read one directory (OpenLDAP or Active Directory) with `ldaps://` or StartTLS, and SHALL
check TLS (the CA file when set, else the CA certificates of the system, and the host name). It SHALL bind with the
password read by the name of the secret of the source, read every search in pages, and follow no referral. It SHALL
send the record types `person`, `team` and `membership` in full, keyed by `entryUUID` or `objectGUID`, in the field
names of the party module, which writes them (`party.sync_parties`). It SHALL log counts only: no name, user name,
email address, DN or password in a log, a span, a job result or an error text.

#### Scenario: AC1 people, teams and memberships are created

- **WHEN** the job `recon.collect` of an `ldap` source runs against a test directory, and its first run is approved
- **THEN** the people (with their manager), the teams and the memberships exist in the party module, with history of
  origin `sync` and the actor of the source

#### Scenario: AC2 a person removed from the directory is deactivated after the grace

- **WHEN** a person is no longer in the directory, for as many runs as the grace of the source
- **THEN** the person is deactivated, never deleted, and their memberships are removed; before the end of the grace
  nothing changes

#### Scenario: AC3 a team that holds a grant keeps its members

- **WHEN** the check of writes is on and the directory adds a member to a team that holds an access grant
- **THEN** that membership is not written and its record is an error that says only an administrator can change the
  members of such a team; other memberships are written

#### Scenario: AC4 no personal data in logs, spans or job results

- **WHEN** the runs of AC1 and AC2 are done, and a run fails on a wrong password
- **THEN** no log, span, job result or job error holds a name, a user name, an email address, a DN or the password

#### Scenario: AC5 TLS is checked

- **WHEN** the certificate of the directory is not signed by the CA file, or does not name the host, with `ldaps://`
  or StartTLS
- **THEN** the collect fails before the bind, and the password is not sent
