# Delta for cmdb-core

## ADDED Requirements

### Requirement: Templates of items

A template SHALL keep a name, a description, a class, an organization
(none: for every organization) and the values of a new item: lifecycle,
business criticality, product model, operating system and attributes,
each one optional. Its code SHALL be made by the server from the name and
SHALL never change, nor its class. A template SHALL NOT be an item: it is
in no list of items, search, report or uniqueness rule. The values SHALL
be checked against the data model on every write that sets them (a
concrete class that is not deprecated, a known lifecycle state and
criticality, models of a kind the class takes, attributes the class
defines with the right type, and no attribute of type `ci_ref`, whose
item id other readers may not see); a required attribute MAY be missing. A
template whose values no longer fit the data model SHALL be marked
`needs_fix` with the reason, and the list SHALL still answer.

#### Scenario: AC1 values are checked

- **WHEN** a template names an unknown class, an abstract class, an
  unknown lifecycle state, an attribute the class does not define, a
  value of the wrong type, a reference to an item, or a model of a kind the class does not take
- **THEN** the answer is 422 with the reason, and nothing is saved

#### Scenario: AC2 a model goes away

- **WHEN** the product model of a template is deleted
- **THEN** the template shows `needs_fix` with "unknown product model",
  and the list of templates still answers

### Requirement: Who manages and who reads templates

The database SHALL check every write of a template (403): an
administrator manages every template; a template for every organization
needs an administrator; a template of an organization needs a role that
may write, the right `create` on its class and write access to the
organization, for the old row and for the new organization. A read-only
role SHALL manage none. Every role SHALL read the templates for every
organization and those of the organizations it may read; with read
isolation, a template of another organization SHALL answer 404, as an
unknown one. Every write SHALL keep a version with its change set, and a
version SHALL be visible only to the readers of its organization.

#### Scenario: AC3 a writer of one unit

- **WHEN** a product owner of unit A saves a template for unit A, for
  unit B and for every organization
- **THEN** the first is saved, the two others are refused with 403, and
  unit B does not see the template of unit A

#### Scenario: AC4 the right on the class

- **WHEN** the role of a writer loses the right `create` on a class
- **THEN** the writer can no longer save or change templates of that
  class, and `may_change` is false

#### Scenario: AC5 a stale change

- **WHEN** a change sends a `row_version` that is no longer current
- **THEN** the answer is 409 and nothing changes
