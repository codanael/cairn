# Delta for api-service

## ADDED Requirements

### Requirement: The API log of one item

`GET /audit/calls?ci_id=` SHALL give only the calls whose address names this
item (`path_params.ci_id`), with the other filters, to the same readers as
the rest of the log (administrators and the RSSI). The address keeps the id
as it was typed, so the id SHALL be compared in lower case: a call on
`/cis/<ID IN UPPER CASE>` is found too. The statement SHALL use the index
`api_call_ci_idx` of migration 0076 (on `lower(path_params ->> 'ci_id')`).

#### Scenario: AC1 the calls on one item

- **WHEN** an administrator changes two items and a product owner is refused
  a delete of the first one
- **THEN** `GET /audit/calls?ci_id=<first>` gives the refused delete and the
  change of the first item only
- **AND** a product owner gets 403, and an id that is not a UUID gets 422

#### Scenario: AC1b an id typed in upper case

- **WHEN** a call names the item with its id in upper case
- **THEN** `GET /audit/calls?ci_id=<id>` gives that call too
