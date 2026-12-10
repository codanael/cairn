# Delta for web-ui

## ADDED Requirements

### Requirement: Which source wins page

A "Which source wins" page, linked from the Sources page and loaded on first use, SHALL list the priority of each
source and the rules by class, field and source. Administrators SHALL add, change and remove rules and save them with
the change fields; a wrong rule SHALL be named before anything is sent. Other users SHALL read them.

#### Scenario: An administrator puts a source before edits by hand

- **WHEN** an administrator adds a rule "Edits by hand 200 for the attribute cpu_count of virtual machines" and a rule
  "vCenter 150 for every field of every item", and saves
- **THEN** the page says the rules are saved and lists them; an edit of the CPU count of an item vCenter claims is
  then refused with a message that names vCenter
