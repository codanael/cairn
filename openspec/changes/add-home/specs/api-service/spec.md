# Delta for api-service

## ADDED Requirements

### Requirement: The caller is a person

`GET /me` SHALL give `person_id`, the active person whose Keycloak subject
is the caller's, and null when there is none, with sign-in off, for a
machine client and for a user with no role. A contact test of a search
SHALL take the value `me` for `party`: the caller's person and the active
teams they are in. It SHALL follow the read scope of the caller, and a
caller with no person SHALL get an empty answer, not an error. `members`
with `me` SHALL be refused (422). A shared search "My items" SHALL be
there after the migrations.

#### Scenario: AC1 the signed-in user is a person

- **WHEN** a user whose Keycloak subject is that of an active person calls
  `GET /me`
- **THEN** `person_id` is the id of that person; for a user that no
  person has, an inactive person, a machine client, a user with no role
  and with sign-in off, it is null

#### Scenario: AC2 `me` finds the items of the person and of their teams

- **WHEN** a person searches with `{"contact": "owner", "party": "me"}`
- **THEN** the answer has the items they own, or one of their teams owns,
  among the items they may read, and no item of another unit

#### Scenario: AC3 no person, no items

- **WHEN** a caller with no person, or sign-in off, searches with `me`
- **THEN** the answer is 200 with no item

#### Scenario: AC4 "My items"

- **WHEN** two people open the shared search "My items"
- **THEN** each gets the items they or their teams own or support; only an
  administrator may change the search
