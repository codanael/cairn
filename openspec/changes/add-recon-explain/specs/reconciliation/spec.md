# Delta for reconciliation

## ADDED Requirements

### Requirement: The raw records of an item only for those who may see them

`GET /cis/{ci_id}/sources` SHALL list the records of the sources linked to the item that the caller may read. It SHALL
give the raw payload of a record only when the caller may see the records of its source: a trusted caller, or a caller
with a role that may write who may write in the organization of the source. Otherwise the payload SHALL be null.

#### Scenario: A reader sees the record but not its payload

- **WHEN** a user whose roles only read opens the sources of an item that a source has a record of
- **THEN** the record is listed with its source, key and state, its payload is null, and `may_unlock` is false

#### Scenario: The payload follows the write scope

- **WHEN** the check of writes is on, and a writer of unit A reads an item that has records of a source of unit A and
  of a source of unit B
- **THEN** the payload of the first record is given and the payload of the second is null; with reading by
  organization on, the second record is not listed

#### Scenario: A reader may not unlock

- **WHEN** a user whose roles only read unlocks a field set by hand
- **THEN** the answer is 403 and the field stays set by hand
