# Delta for web-ui

## ADDED Requirements

### Requirement: Files in the tab Activity

"Files and links" SHALL list the files of the item with their name,
size, who added them, when, and "Not scanned" when no virus scan is set
up. Every reader SHALL be able to download a file, saved under its name.
"Add a file" (a drop zone with a file field) and "Remove" SHALL show only
to who may change the item. A file over the limit SHALL be refused before
it is sent. The section SHALL stay in its own chunk: the first download
SHALL NOT grow.

#### Scenario: AC8 a writer and a reader

- **WHEN** a product owner adds a file and downloads it, then a risk manager
  opens the tab Activity
- **THEN** both see the file and get the same bytes, and the risk manager sees
  no "Add a file" nor "Remove"
