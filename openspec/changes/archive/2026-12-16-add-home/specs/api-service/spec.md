# Delta for api-service

## ADDED Requirements

### Requirement: The caller is a person

`GET /me/person` SHALL give `person_id`, the active person whose Keycloak
subject is the caller's, read in one statement as the caller (read
isolation and tenancy apply), and null when there is none, with sign-in
off and for a machine client. Like every data route it SHALL need a role
(403 without one). A contact test of a search
SHALL take the value `me` for `party`: the caller's person and the active
teams they are in. It SHALL follow the read scope of the caller, and a
caller with no person SHALL get an empty answer, not an error. `members`
with `me` SHALL be refused (422). `GET /me` SHALL read no database and
SHALL not give `person_id`.

#### Scenario: AC1 the signed-in user is a person

- **WHEN** a user whose Keycloak subject is that of an active person calls
  `GET /me/person`
- **THEN** `person_id` is the id of that person; for a user that no
  person has, an inactive person, a machine client and with sign-in off,
  it is null; a user with no role gets 403

#### Scenario: AC2 `me` finds the items of the person and of their teams

- **WHEN** a person searches with `{"contact": "owner", "party": "me"}`
- **THEN** the answer has the items they own, or one of their teams owns,
  among the items they may read, and no item of another unit

#### Scenario: AC3 no person, no items

- **WHEN** a caller with no person, or sign-in off, searches with `me`
- **THEN** the answer is 200 with no item

#### Scenario: AC4 the search of "My items"

- **WHEN** two people search with `me` as owner, business owner,
  technical owner or support team (the query of the block "My items" of
  Home)
- **THEN** each gets the items they or their teams own or support, among
  the items they may read

#### Scenario: AC5 the sign-in never waits on the database

- **WHEN** a person calls `GET /me` and the database does not answer
- **THEN** the answer is 200 at once, with the token's facts only and no
  `person_id`; `GET /me/person` answers null without the database for a
  caller who cannot be a person (sign-in off, machine client),
  and 503 for a person
