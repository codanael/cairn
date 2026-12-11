# Delta for web-ui

## ADDED Requirements

### Requirement: Search the item list everywhere

The search box of the item list SHALL offer "Search in: Name" (the default,
as before) and "Everywhere". With "Everywhere", the words SHALL be found in
the names, the attribute values and the identifiers. The choice SHALL stay
in the address of the page.

#### Scenario: AC5 Name or Everywhere

- **WHEN** a person types the engine of a database, or a part of a serial
  number, with "Everywhere"
- **THEN** the items that hold it are listed, the choice and the words stay
  after a reload, "Name" finds nothing for them, and more than 5 words show
  a plain message
