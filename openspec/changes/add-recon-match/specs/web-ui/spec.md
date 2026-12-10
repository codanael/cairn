# Delta for web-ui

## ADDED Requirements

### Requirement: Mapping page

The page of a source SHALL link to "Mapping and owner rules". Administrators SHALL edit the mapping rows and the owner
rules there, each saved with the change fields; a wrong row SHALL be named before anything is sent. Other users SHALL
read them.

#### Scenario: An administrator maps a record type

- **WHEN** an administrator adds a `name` row that creates items and an identifier row, and saves
- **THEN** the page says the mapping is saved, and after a reload shows the rows in order

### Requirement: Identification rules page

An "Identification rules" page SHALL list the rules by class with their order, kinds and scope in words.
Administrators SHALL change the rules of one class.

#### Scenario: An administrator adds a rule

- **WHEN** an administrator picks a class, adds a rule "name" and saves
- **THEN** the page says the rules are saved, and the list shows the class with "Class and name"

### Requirement: Records to review page

A "Records to review" page SHALL list the records that wait for a person, with why and the items found. A person SHALL
link a record to a picked item, make it a new item, or ignore it.

#### Scenario: A person links a record

- **WHEN** a record matches two items and a person picks one and presses "Link"
- **THEN** the row shows the decision and who made it
