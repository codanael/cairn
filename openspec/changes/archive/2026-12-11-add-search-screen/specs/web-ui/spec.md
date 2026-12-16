# Delta for web-ui

## ADDED Requirements

### Requirement: Search screen

The UI SHALL have a page `/search`, loaded on first use and linked from the
main navigation. A person SHALL build a query of the filter engine with
controls only: a class, words to find, conditions on fields with a test and a
value that fit the field, groups that match all, any or none of their
conditions, linked items up to 3 levels deep, and contacts. The page SHALL
read the query back in one plain sentence, and SHALL show the result table
with columns to choose, sort by a click on a header, the total and pages.

#### Scenario: AC1 build the example of the design without JSON

- **WHEN** a person chooses the class Server, adds "Lifecycle is Active", a
  linked item "hosts" whose linked item "is contained in" has the Billing
  team as owner, and the columns name, organization, OS family and end of
  support, then sorts by name
- **THEN** the address holds the query of design section 2.1 (with the id
  of the team), the sentence reads it back, and only the matching server is
  listed

### Requirement: The search stays in the address

The query of the search screen SHALL be kept in the address of the page.
Opening that address SHALL fill the form and run the same search. A change of
the columns or of the sort SHALL keep the conditions being built.

#### Scenario: AC2 reload

- **WHEN** a person reloads the page of a search, or opens its address
- **THEN** the class, the conditions, the sentence, the columns, the sort and
  the results are the same

### Requirement: Errors where they are, and the read scope

Before a search runs, the page SHALL say which condition is not complete, and
SHALL show the errors of `POST /search/check` on the condition, the class,
the text or the columns they are about. The results SHALL hold only the items
the user may read.

#### Scenario: AC3 a user of one unit

- **WHEN** a user of one unit searches by class, by words, or by linked items
  that belong to another unit
- **THEN** only their items and the shared ones are listed, and a shared item
  does not match through items of another unit

#### Scenario: AC4 errors and the keyboard

- **WHEN** a condition has no field, or a value the field does not take, and
  a person uses only the keyboard
- **THEN** the message shows under that condition, the focus goes to it, a
  new condition gets the focus, a removed one gives it to "Add a condition",
  and Enter in the text box runs the search

#### Scenario: AC5 the first download

- **WHEN** the UI is built
- **THEN** the search page is a separate chunk and the first download stays
  at or under 450 kB
