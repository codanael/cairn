# Delta for web-ui

## ADDED Requirements

### Requirement: Attributes on the relationships of an item

The relationships of the item page SHALL show the attributes of each relationship on its line, with the labels and the
list values of its type (`Port: 443 · Protocol: HTTPS`). A user who may link the items SHALL change them with a form of
the fields of the type (the controls and checks of the item form), which sends only the changed values and the
version of the relationship; a change made by someone else in the meantime SHALL be said. The form that adds a
relationship SHALL show the fields of the attributes of the chosen type. The tooltip of a graph edge SHALL give the
attributes of its relationship. No new lazy chunk.

#### Scenario: AC7 item page

- **WHEN** a user opens an application instance that sends data to another one with HTTPS on port 443, changes the
  port to a text, then to 8443 with the protocol TCP, then adds a data flow to a database with TCP, 5432 and "both
  ways"
- **THEN** the line shows the values; the text is refused in the form with "Port must be a whole number."; after the
  save the line and the database have the new values and the history has `attrs.port: 443 → 8443`; the new
  relationship has its three values

### Requirement: Attributes of relationship types on the data model page

The relationship types of the data model page SHALL list their attributes (label, type, required). An administrator
SHALL add an attribute to a type and change one, with the attribute form of classes, without the type "Link to an
item" and without a value to fill.

#### Scenario: AC8 data model page

- **WHEN** an administrator adds a yes-or-no attribute `encrypted` to "sends data to"
- **THEN** the type lists it, the database has it, and the recent changes show "Relationship attribute added:
  data_flow.encrypted"
