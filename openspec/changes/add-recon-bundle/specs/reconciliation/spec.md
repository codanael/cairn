# Delta for reconciliation

## ADDED Requirements

### Requirement: A JSON bundle loads as one run of its source

A bundle SHALL be one JSON object with `source`, optional `full`, `cis` (items in Cairn's own field names with a `key`
and optional `links`) and optional `relationships` (by key). It SHALL load as one run of its source, through `POST
/imports/bundle` (up to 10 MiB) or `python -m cairn.recon.load bundle.json` (any size, in batches through the push
API). Every problem of the bundle SHALL be listed and nothing loaded; a link SHALL name a key of the bundle or an item
by identifier.

#### Scenario: AC1 a bundle with items and links loads through the API and the command line

- **WHEN** a bundle of a server and two virtual machines that run on it is loaded through the API, or with the command
  line in batches of one record
- **THEN** after the run the three items and the two relationships exist, written as the source

#### Scenario: AC2 loading twice changes nothing

- **WHEN** the same bundle is loaded a second time
- **THEN** the run is done, and no item, value, relationship, version or claim changes

#### Scenario: AC3 a link to a key that is not in the bundle is reported

- **WHEN** a bundle has a link to the key `esx-9` that no item of the bundle has
- **THEN** the API answers 422 and the command line exits with 1, each naming the item, the link and the key, and no
  run is opened
