# Delta for reporting

## ADDED Requirements

### Requirement: Every person writes their own dashboards through the API

`POST /dashboards`, `PATCH /dashboards/{code}` and `DELETE /dashboards/{code}`
SHALL make, change and delete dashboards for every role, the read-only roles
too. The server SHALL make the code from the name. The triggers of the
database SHALL check every write: sharing with an organization needs a role
that may write and write access to it, sharing with everyone needs an
administrator, and only the owner or an administrator changes or deletes a
dashboard (403); every widget must run for the caller (422, naming the
widget). A dashboard the caller may not open SHALL answer 404 to every call.
A change with an old `row_version` SHALL answer 409.

#### Scenario: AC1 a read-only role makes its own dashboard

- **WHEN** a person with a read-only role makes, changes, stars and deletes
  a private dashboard through the API
- **THEN** each call succeeds, the owner is that person, the code comes from
  the name (`my-apps`, then `my-apps-2`), and the stars go with the dashboard

#### Scenario: AC2 sharing and changes follow the rules of saved searches

- **WHEN** a read-only role, a writer and an administrator share dashboards,
  and others try to change them
- **THEN** only the writer's share with its own organization and the
  administrator's share with everyone are saved, others get 403 (or 404 for
  a dashboard they may not open), and shared dashboards keep versions

#### Scenario: AC3 a widget that does not run is refused

- **WHEN** a dashboard is saved with a widget that names a field that does
  not group, a saved search that is gone, or keys its kind does not have
- **THEN** the save answers 422 with the place of the widget, and nothing
  is written

### Requirement: The preview computes as the caller and writes nothing

`POST /dashboards/preview` SHALL compute 1 to 12 widgets that are not saved,
as `GET /dashboards/{code}/data` does, as the caller, and SHALL write
nothing.

#### Scenario: AC4 two units preview the same widgets

- **WHEN** two units preview the same widgets, through the API and by SQL as
  `cairn_scoped`
- **THEN** each gets its own numbers and nothing of the other unit; a
  widget that does not run, or that names a private search of another
  person, gives `needs_fix`; no dashboard and no version is written

### Requirement: Stars on dashboards

`PUT` and `DELETE /dashboards/{code}/favourite` SHALL set and remove the
caller's star. `GET /dashboards` SHALL list the starred dashboards first;
`favourites=true` only them. Row level security SHALL let a person star
only a dashboard they may read, and only for themselves.

#### Scenario: AC5 stars are the caller's own

- **WHEN** a person stars dashboards and a saved search, and another person
  tries to star or change their stars by SQL as `cairn_scoped`
- **THEN** the two lists of stars stay apart, a star on a dashboard the
  caller may not read is refused, and a star never moves
