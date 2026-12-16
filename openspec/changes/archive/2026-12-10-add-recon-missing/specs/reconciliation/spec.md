# Delta for reconciliation

## ADDED Requirements

### Requirement: Missing records follow the policy after a grace

Only a full run SHALL count a record of its types that it did not send as missing. When a record has been missing for
`missing_grace_runs` full runs, the run SHALL remove the claims of the source on its item, and each field SHALL take
the winner of the claims left. When a sync created the item and no other source still sees it, the policy of the
source SHALL apply: `nothing`, `mark` (default: the record is `gone`), `retire` (through the lifecycle rules) or
`delete` (soft delete). `retire` and `delete` SHALL need the rights of the source on the class.

#### Scenario: AC1 one missing run changes nothing, then the policy applies

- **WHEN** a source with the policy `retire` and a grace of 2 runs sends a full run without a record, and then a
  second one
- **THEN** after the first run the item is unchanged, and after the second the item is `retired` and the record is
  `gone`

#### Scenario: AC2 a partial run marks nothing missing

- **WHEN** a source sends a run that is not full without a record
- **THEN** the record is not counted missing and its item keeps its claims

#### Scenario: AC3 an item another source sees only loses claims

- **WHEN** a record is missing past the grace and its item was made by a person, or another source still sees it
- **THEN** the item loses the claims of this source and keeps its lifecycle, and its fields take the next winner

### Requirement: The safety stop

Before any write, a run SHALL wait for a person in the state `planned`, with every reason in `stop_reason`, when it is
the first run of its source, its mode is `review`, it has no record, its missing records are more than
`stop_missing_pct` of the live records, its creates or updates are more than `stop_create_pct` or `stop_update_pct` of
the records known before it, or it is a full run with fewer records than `stop_min_records_pct` of the last full run
applied. An administrator, or an importer with write access to the organization of the source, SHALL be able to
approve it; it is then planned again and applied without the stop.

#### Scenario: AC4 eleven percent missing with a limit of ten

- **WHEN** a full run misses 11% of the records of a source with a limit of 10%
- **THEN** the run waits in `planned` with the reason, and nothing is written; after approval it is applied

#### Scenario: AC5 a run with zero records

- **WHEN** a source sends a full run with no record
- **THEN** the run waits in `planned` and nothing is written

### Requirement: Stale records and silent sources

For a source with `stale_after_hours`, a record not seen for that time SHALL count as missing only inside a run of
that source that is applied. A daily job SHALL note a source with no successful run for that time (24 hours when not
set) as silent, and SHALL change no item.

#### Scenario: AC6 a source with no run for a week

- **WHEN** a source has no run for a week and the daily check runs
- **THEN** the source shows "no successful run since" and no item is retired or changed

### Requirement: Seen again

A record sent again after its claims were dropped SHALL get its claims back. When the sync deleted its item, the item
SHALL be restored as the source. When a person deleted it, the record SHALL become `suppressed` and wait in the review
queue.

#### Scenario: AC7 restore or review

- **WHEN** a record comes back whose item the sync deleted, and another whose item a person deleted
- **THEN** the first item is restored, and the second record is in the review queue with the status `suppressed`

### Requirement: No empty change set

A run that changes nothing SHALL leave no change set of the origin `sync`, also when it only notes that items were
seen again.

#### Scenario: A daily run that changes nothing

- **WHEN** a source sends the same records a day later
- **THEN** `last_seen_at` moves and no new change set of a sync is made
