# Delta for web-ui

## ADDED Requirements

### Requirement: Linked records of an item

The pages of applications, components, application instances and
workloads SHALL have a "Linked records" section, loaded on first use, that
lists the linked records by source with their role, when they were last
seen (or that the source no longer sends them), how the link was made and
a link to open them in the tool. A person who may change the item SHALL
link records with "Link a source" (tool, search, records, role) and
unlink them, marking a link wrong if needed. On an application the section
SHALL list the links of its components and instances, read only.

#### Scenario: link a repository

- **WHEN** a person opens "Link a source" on a component, picks the tool,
  searches, picks a record and links it
- **THEN** the section shows the record with the role guessed from its
  type and who linked it, and the application page shows it read only

### Requirement: Records to link

A page "Records to link", loaded on first use, SHALL list the records with
no item, by source, so that a person links one to an item they find, or
ignores it, and can list the ignored records to stop ignoring them.

#### Scenario: bulk work

- **WHEN** a person links one record to an item and ignores another
- **THEN** both leave the list, and the ignored one is in the ignored list
