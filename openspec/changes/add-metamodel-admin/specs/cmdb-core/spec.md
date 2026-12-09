# Delta for cmdb-core

## ADDED Requirements

### Requirement: Typed attributes

The metamodel SHALL offer the attribute types `url` (http or https only),
`email`, `phone` (international format, `+` and 7 to 15 digits), `duration`
(ISO 8601) and `markdown` (text). A value that does not fit its type SHALL
be refused (422), through the API and the CSV import, with a message that
names the expected format.

#### Scenario: AC1 each new type

- **WHEN** a client stores valid and invalid values of each new type, such
  as `javascript:alert(1)` as a URL
- **THEN** the valid ones are stored and the invalid ones refused

### Requirement: Only administrators change the metamodel

Administrators SHALL add and change classes, attributes, relationship types
and relationship rules through the API. Other roles SHALL be refused (403),
also on a direct SQL write with their roles. Every role SHALL read the
metamodel (`GET /metamodel`).

#### Scenario: AC2 roles

- **WHEN** a product owner, an importer and an RSSI try to add a class, and
  an administrator does
- **THEN** the first three are refused with 403, the administrator gets 201,
  and every role reads the new class

### Requirement: Changes keep the items valid

Codes and the parent of a class SHALL be final. A class with live items
SHALL NOT become abstract. A class with items SHALL NOT be deleted; it SHALL
be deprecated instead, after which it takes no new items while its items
stay. A type change SHALL be refused while a live value does not fit it. An
attribute SHALL become required only when every live item has a value, or
with a value that fills the others. The codes `class`, `name`, `lifecycle`,
`organization` and `criticality` SHALL be refused for attributes. A rule
SHALL NOT be deleted, nor its maximum lowered, while live relationships need
it.

#### Scenario: AC3 rules of change

- **WHEN** an administrator makes a class with items abstract, deletes it,
  changes a text attribute with a free text value to `url`, makes an
  attribute required that items lack, and deletes a rule in use
- **THEN** each change is refused with 422 and a reason; deprecating the
  class, fixing the value, giving a value to fill and adding a wider rule
  first make them work

### Requirement: History of the metamodel

Every change of a class, an attribute, a relationship type or a rule SHALL
be kept with its change set (who, why, ticket), newest first in
`GET /metamodel/history`, and SHALL move the version of `GET /metamodel`.

#### Scenario: AC4 history

- **WHEN** an administrator adds a class, an attribute and a rule, and
  changes them
- **THEN** the history lists each change with the fields before and after
  and who made it, and the version is the id of the latest change

### Requirement: A new class works without code

A class added through the API SHALL be usable at once for items through the
API and the CSV import, and SHALL be in the rights matrix with the rights of
the classes above it.

#### Scenario: AC5 end to end

- **WHEN** an administrator adds a class under `application` with typed
  attributes
- **THEN** items of it are created through the API and the CSV import, a
  wrong value is named in the CSV check, and the rights matrix lists it
