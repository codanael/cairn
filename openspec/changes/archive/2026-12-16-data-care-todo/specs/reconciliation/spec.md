# Delta for reconciliation

## ADDED Requirements

### Requirement: The runs that need action

`GET /sync-runs` SHALL accept `needs_action=true`, which SHALL keep only the
runs that wait for approval (held by the safety stop or not) and the failed
runs that are the newest run of their source. For a file import (the import
by hand, where each person sees only their own runs), the newest run SHALL
be the newest import of the same person, so each person's last import
decides for them and the answer does not depend on who reads. Another filter
given with it SHALL hold too.

#### Scenario: AC3 a failure needs action until the source runs again

- **WHEN** the newest run of a source failed
- **THEN** `GET /sync-runs?needs_action=true` lists it, and not an older
  failed run of that source
- **AND** once a newer run of that source is done, the failure is no
  longer listed

#### Scenario: AC8 each person's last import decides for them

- **WHEN** a person's file import failed and another person imports a file
  after it
- **THEN** the failed import still needs action, for that person and for an
  administrator
- **AND** once the same person imports again and it is done, it is no
  longer listed
