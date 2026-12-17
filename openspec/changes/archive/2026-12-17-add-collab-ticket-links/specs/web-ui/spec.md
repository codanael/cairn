# Delta for web-ui

## ADDED Requirements

### Requirement: Tickets in the tab Activity

"Files and links" SHALL have a block "Tickets": each ticket link as a link
to its ticket (only an http or https address), with its label, who added
it and when. "Add a ticket link" (the tool, the default one first, the
reference and a label) and "Remove" SHALL show only to who may change the
item. The form SHALL check only plain rules (length, invisible
characters) and show the reason of the server when it refuses a
reference; the browser SHALL NOT run the pattern of the tool. In the
history of an item, the ticket of a change SHALL be a link when the server
gives its address (`GET /ticket-links`, one call for the distinct
references of the shown rows).

#### Scenario: AC7 a writer and a reader

- **WHEN** a product owner adds the ticket `OPS-12` to an item, then a risk
  manager opens the tab Activity
- **THEN** both see the link to `https://jira.example/browse/OPS-12`, and the
  risk manager sees no "Add a ticket link" nor "Remove"

### Requirement: The page Ticket tools

The page "Ticket tools" (`/ticket-tools`, Administration area, group
System) SHALL list the tools with their address, an example link, the form
of their references, the default one and whether each is on. Only an
administrator SHALL see "Add a ticket tool", "Change" and "Remove". The
page SHALL load on first use.

#### Scenario: AC8 an administrator adds Jira

- **WHEN** an administrator adds a tool with an address without `{ref}`,
  then with `https://jira.example/browse/{ref}`
- **THEN** the first is refused with the reason, and the second shows
  "OPS-12 gives `https://jira.example/browse/OPS-12`"
