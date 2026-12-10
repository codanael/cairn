# Delta for web-ui

## ADDED Requirements

### Requirement: Import a CSV file with a column mapping

The page "Import a CSV file with a column mapping" SHALL let a person choose a file source (the import by hand by
default), send a file, see each column with its first values and the proposed field, change the fields or choose a
class for every row, check the file, read what the import changes (errors first), and import it all or nothing
(default) or in batches. A plan with errors SHALL not offer to import. The run SHALL be in the address, so the page can
be opened again. The old import page SHALL link to it.

#### Scenario: A person maps and imports a file

- **WHEN** a person sends a file with the columns `Host` and `CPUs`, maps them to `name` and `cpu_count`, chooses the
  class, checks the file and presses "Import 2 rows"
- **THEN** the page says "Imported" and links to the new items

#### Scenario: A file with a bad row

- **WHEN** the plan of a file has an error
- **THEN** the row with the error is listed first with its message, and the import button is disabled
