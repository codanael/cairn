# Delta for web-ui

## ADDED Requirements

### Requirement: Home per profile

The UI SHALL have a page `/home`, loaded on first use, with the blocks of
the profile of the person: starred dashboards ("Overview" when none is
starred), starred searches ("My items" first), and data quality by
organization, as the UX plan section 5.1 gives them per profile. Each
block SHALL be its own request, show its own error, and say the next step
when it is empty. A person with a role who signs in on the start page
SHALL land on Home; a sign-in that started on another page SHALL go back
to it. With sign-in off, the item list SHALL stay the start page. A person
who signed in SHALL have a link "Home" at the top of the work navigation.

#### Scenario: AC1 each role lands on Home

- **WHEN** a person with a role signs in on the start page
- **THEN** Home opens with the blocks of their profile, and the link
  "Home" is the first link of the navigation and the current one

#### Scenario: AC2 open mode keeps the item list

- **WHEN** a person opens the UI with sign-in off
- **THEN** the item list opens, and there is no link "Home"

#### Scenario: AC3 empty blocks say the next step

- **WHEN** a person has starred no dashboard and no search, or their
  sign-in is linked to no person
- **THEN** each block says so with one link to the page where they can
  act, and "My items" says why it finds nothing

#### Scenario: AC4 keyboard

- **WHEN** a person uses only the keyboard
- **THEN** "Home" comes right after the brand link, and every link of the
  blocks opens its page with Enter
