# Delta for reconciliation

## ADDED Requirements

### Requirement: The runs that need action

`GET /sync-runs` SHALL accept `needs_action=true`, which SHALL keep only the
runs that wait for approval (held by the safety stop or not) and the failed
runs that are the newest run of their source. Another filter given with it
SHALL hold too.

#### Scenario: AC3 a failure needs action until the source runs again

- **WHEN** the newest run of a source failed
- **THEN** `GET /sync-runs?needs_action=true` lists it, and not an older
  failed run of that source
- **AND** once a newer run of that source is done, the failure is no
  longer listed
