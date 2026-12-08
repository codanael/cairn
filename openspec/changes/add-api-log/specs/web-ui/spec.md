# Delta for web-ui

## ADDED Requirements

### Requirement: API log page

The UI SHALL have an "API log" page and a navigation link to it for administrators and the RSSI (and for everyone
with sign-in off); other users SHALL NOT see the link, and opening the page SHALL lead them to the home page. The page
SHALL list the calls newest first (time in UTC, who and their roles, method and route with its parameters, result,
web UI or API, change set, duration), with filters for who, route, result ("Refused (401 or 403)" or one status) and a
range of days, kept in the URL, and buttons for newer and older pages.

#### Scenario: AC7 an admin reads the log

- **WHEN** an admin creates an item, a call without a token is refused, and the admin opens the API log, then shows
  only refused calls, then only their own calls
- **THEN** the page shows the creation with the admin, 201, Web UI and its change set; then only the refused call;
  then only the admin's calls; a product owner sees no link and lands on the list of items
