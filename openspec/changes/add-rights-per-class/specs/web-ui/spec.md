# Delta for web-ui

## ADDED Requirements

### Requirement: Rights page

The UI SHALL have a "Rights" page for every role: one table per role that may write, with a row per class (parents
first) and a column per action. For an administrator (or with sign-in off) each cell SHALL be a choice "Inherited"
(with the inherited value), "Yes" or "No", saved together with a reason; for the others the cells SHALL be read-only.
The page SHALL list the roles that only read, and the recent changes (when, role, class, action, change, by, reason).

#### Scenario: AC7 admin edits the matrix

- **WHEN** an admin sets "Importer, Server, Delete" to "Yes" and saves with a reason
- **THEN** the page says the rights are saved and the recent changes show the admin and the reason; a risk manager
  sees the matrix without choices and without a save button

### Requirement: Buttons per class

The UI SHALL read `GET /me/rights` after sign-in and show Edit, Delete, relationship and import actions only when the
user's rights allow them for the class of the item. While the rights load nothing is shown; if they cannot be read,
the writer roles decide as before. Opening `/cis/:id/edit` without the right to change items of that class SHALL lead
to the item page. The Rights page SHALL send the version it read and, on 409, say plainly that someone else changed
the rights and that the page must be reloaded.

#### Scenario: AC8 product owner and server

- **WHEN** product owners may not change hosts, and a product owner opens a server, then an application
- **THEN** the server page shows no Edit and no Delete; the application page shows both and the edit is saved; a risk
  manager sees no edit buttons
