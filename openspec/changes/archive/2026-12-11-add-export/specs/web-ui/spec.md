# Delta for web-ui

## ADDED Requirements

### Requirement: Export panel of the search screen

The search screen SHALL have an "Export" button that opens a small panel:
the format (CSV or Excel), the separator (CSV only: comma or semicolon),
the column names (codes, to import the file again, or labels) and
"Download". The browser SHALL save the file of the search that ran, with
the user's token and the file name the server gives. An error SHALL show
in words in the panel.

#### Scenario: AC7 download a search

- **WHEN** a person opens a search of servers, opens the Export panel,
  chooses CSV with semicolons, then Excel with labels, and clicks Download
- **THEN** the browser saves `cairn-server-<date>.csv` with the servers of
  the search in its order, then an Excel file with the labels, the panel
  says what was downloaded, and a refused export shows its reason
