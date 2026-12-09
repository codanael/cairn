# Delta for cmdb-core

## ADDED Requirements

### Requirement: Identifiers of an item

An item SHALL have any number of identifiers, each with a kind, a value, a normalized value and an optional source.
The kinds SHALL be data (`cmdb.identifier_kind`), each with a normalization: `upper`, `lower`, `fqdn`, `mac` or
`exact`. A value SHALL be trimmed, at most 500 characters and not empty; a value the kind cannot normalize SHALL be
refused with CMD01 (422). An item SHALL NOT have the same normalized value of a kind twice (CMD05, 409). Writing an
identifier SHALL need the right to update the item's class and write access to its organization (CMD03, 403), and a
change set; each change SHALL be a version in the history of the item.

#### Scenario: AC1 normalization and history

- **WHEN** a caller creates a server with the serial number ` cz-123 `, the host name `Web01.Example.COM.` and the
  MAC address `00-50-56-AB-CD-EF`, then changes the list with `PATCH /cis/{id}` and removes one identifier
- **THEN** the normalized values are `CZ-123`, `web01.example.com` and `00:50:56:ab:cd:ef`, the MAC address keeps the
  value as given and its source; an invalid MAC address, an unknown kind and a host name with a space are refused
  with 422 and nothing is written; the same serial number twice on the item is refused with 409; the history of the
  item has the added, changed and removed versions with the label of the kind

#### Scenario: AC2 rights by the database

- **WHEN** a caller whose role may not update the class adds an identifier in SQL, a write without a change set does
  the same, and a product owner adds a rule
- **THEN** the first and the third are refused with CMD03, the second with CMD01

### Requirement: Uniqueness rules

An administrator SHALL add and remove rules: on a class and its subclasses, on an identifier kind or an attribute
(`name` for the name of the item), with the scope `global` or `organization`. Under a rule, no two live items SHALL
have the same value (same normalized identifier, or same attribute value without case and outer spaces), across all
organizations or within each one. The database SHALL enforce it without a race. A refused value SHALL raise CMD05
(409) with a message that names the holder only when the caller may read it. A rule SHALL NOT be added while live
items share a value (CMD01, 422, naming up to 3 values). Each change of a rule SHALL be recorded.

#### Scenario: AC3 rules per class and scope

- **WHEN** an administrator adds a global rule on the serial number of hosts, a per-organization rule on the name of
  servers and a rule on the FQDN attribute of hosts, then items take, change, move and give back values
- **THEN** a virtual machine cannot take the serial number of a server ("Serial number "SN-1" is already used by the
  item "srv-1"") and nothing of the statement is written, an application can; a server can take the name of a server
  of another organization but not of its own, also when it moves there; case and outer spaces do not count; a
  deleted item frees its values; the same rule twice is refused with 409; removing the rule allows the value again
  and is in the history of the rules

#### Scenario: AC4 no race

- **WHEN** two transactions give the same serial number to two servers at the same time
- **THEN** one commits and the other is refused with CMD05

#### Scenario: AC5 rule refused while values are shared

- **WHEN** an administrator adds a rule on a value two live items share, and a user without the admin role adds a
  rule
- **THEN** the first is refused with 422 naming the value and the two items; the second with 403

#### Scenario: AC6 read isolation

- **WHEN** a caller of one organization gives an item a value that an item of another organization holds under a
  global rule, and reads the identifiers, the history and the duplicates
- **THEN** the message says "another item" and names nothing of the other organization; the caller reads only the
  identifiers, versions and pairs of items they may read

### Requirement: Identifiers in the CSV import

The CSV import of items SHALL read `identifier:<kind>` columns. In a dry run it SHALL report, per row, an unknown
kind, a value that is not valid, a value the file gives to several items under a rule, and a value an item the caller
may read holds already under a rule. Applied identifiers SHALL have the source `csv`.

#### Scenario: AC7 CSV import

- **WHEN** a file gives serial numbers and host names to new and existing items, one of them twice
- **THEN** the dry run lists the errors by line; once fixed, the import adds the identifiers with the source `csv`

### Requirement: Duplicates report

`GET /reports/duplicates` SHALL list pairs of live items the caller may read that share a normalized identifier, or
that are of the same class, have the same digits in their name and the same or a very similar name (trigram
similarity of at least 0.8), with the reasons, optionally for one class and its subclasses, a page at a time. Items
that share an identifier SHALL be paired with the oldest of them.

#### Scenario: AC8 duplicates and plan check

- **WHEN** two servers share a serial number written in two ways, two applications are named `Billing-API` and
  `billing api`, and the report runs on the large seed
- **THEN** both pairs are listed with their reasons; on the large seed the report lists the 4 VMs that share a host
  name and takes well under a second (about 80 milliseconds)
