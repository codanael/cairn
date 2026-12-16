# Delta for cmdb-core

## ADDED Requirements

### Requirement: Identifiers of an item

An item SHALL have any number of identifiers, each with a kind, a value, a normalized value and an optional source.
The kinds SHALL be data (`cmdb.identifier_kind`), each with a normalization: `upper`, `lower`, `fqdn`, `mac` or
`exact`. A value SHALL be trimmed, at most 500 characters and not empty; a value the kind cannot normalize SHALL be
refused with CMD01 (422). An item SHALL NOT have the same normalized value of a kind twice (CMD05, 409). Writing an
identifier SHALL need the right to update the item's class and write access to its organization (CMD03, 403), and a
change set; each change SHALL be a version in the history of the item. A change of identifiers SHALL give the item a
new `row_version` (once per request), so `PATCH /cis/{id}` with an older `row_version` is refused with 409.

#### Scenario: AC1 normalization and history

- **WHEN** a caller creates a server with the serial number ` cz-123 `, the host name `Web01.Example.COM.` and the
  MAC address `00-50-56-AB-CD-EF`, then changes the list with `PATCH /cis/{id}` and removes one identifier
- **THEN** the normalized values are `CZ-123`, `web01.example.com` and `00:50:56:ab:cd:ef`, the MAC address keeps the
  value as given and its source; an invalid MAC address, an unknown kind and a host name with a space are refused
  with 422 and nothing is written; the same serial number twice on the item is refused with 409; the history of the
  item has the added, changed and removed versions with the label of the kind

#### Scenario: AC11 no lost update of identifiers

- **WHEN** a client reads an item, someone adds or removes an identifier of it, and the client sends its full list of
  identifiers with the `row_version` it read
- **THEN** the client gets 409; with the current `row_version` the list is written, and the answer gives the new
  `row_version`; a request that changes the item and its identifiers raises it once

#### Scenario: AC2 rights by the database

- **WHEN** a caller whose role may not update the class adds an identifier in SQL, a write without a change set does
  the same, and a product owner adds a rule
- **THEN** the first and the third are refused with CMD03, the second with CMD01

### Requirement: Uniqueness rules

An administrator SHALL add and remove rules: on a class and its subclasses, on an identifier kind or an attribute
(`name` for the name of the item), with the scope `global` or `organization`. Under a rule, no two live items SHALL
have the same value (same normalized identifier, or same attribute value without case and outer spaces; a MAC
address normalized as the `mac` kind, a number without trailing zeros), across all organizations or within each one.
Retired items SHALL keep their values. The database SHALL enforce it without a race, also against a rule added or
deleted at the same time. A refused value SHALL raise CMD05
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

#### Scenario: AC12 races with rules and moves

- **WHEN** a rule is added while an item takes a value another item holds; a rule is deleted while an item of its
  class is written; an item moves into an organization while a new item there takes its name; a retired item holds
  a value; the holder of a name moves to another organization
- **THEN** the rule, or the later write, is refused (CMD01 or CMD05); the write after the delete goes through; the
  new item is refused; the retired item keeps its value; the name is free in the first organization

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
kind, a value that is not valid, a value (identifier, name or attribute) the file gives to several items under a
rule, and a value an item the caller may read holds already under a rule; a new item without an organization is
checked in the default organization. Applied identifiers SHALL have the source `csv`.

#### Scenario: AC7 CSV import

- **WHEN** a file gives serial numbers and host names to new and existing items, one of them twice
- **THEN** the dry run lists the errors by line; once fixed, the import adds the identifiers with the source `csv`

#### Scenario: AC13 CSV rules on names and attributes

- **WHEN** a dry run has a new item without an organization whose name another item of the default organization
  has, a name given twice and an attribute value an item holds, under rules on names and attributes
- **THEN** each of those rows has its error; MAC addresses and numbers written in two ways count as the same value

### Requirement: Duplicates report

`GET /reports/duplicates` SHALL list pairs of live items the caller may read that share a normalized identifier, or
that are of the same class, have the same digits in their name and the same or a very similar name (trigram
similarity of at least 0.8), with the reasons, optionally for one class and its subclasses, a page at a time. Items
that share an identifier, or the same name, SHALL be paired with the oldest of them. The cost SHALL stay near linear
in the number of items, also for a class of many names without digits.

#### Scenario: AC8 duplicates and plan check

- **WHEN** two servers share a serial number written in two ways, two applications are named `Billing-API` and
  `billing api`, and the report runs on the large seed
- **THEN** both pairs are listed with their reasons; on the large seed the report lists the 4 VMs that share a host
  name and takes well under a second (about 80 milliseconds)

#### Scenario: AC14 a large class of names without digits

- **WHEN** the report runs on 2,000 servers whose names have no digits, among them a typo and three copies of a name
- **THEN** it finds the typo and pairs the copies with the oldest of them, in well under a second (as the owner and
  as a scoped caller), and the filter of candidates finds the same pairs as a comparison of every pair
