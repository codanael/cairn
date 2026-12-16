# Delta for web-ui

## ADDED Requirements

### Requirement: Home for the Editor profile

Home SHALL show to a person with the role `product-owner`, before the
other blocks: "Needs your action" (number tiles of their items, then a
table of the items that need an action, with why, criticality and since)
and "Recent changes to your items" (a table of the newest changes). Each
block SHALL be its own request, show its own error, and say the next
step when it is empty. Other profiles, and sign-in off, SHALL not show
them. The tables SHALL have a caption, column headers and the item as
the row header.

#### Scenario: AC1 the owner sees only their own items

- **WHEN** an owner opens Home
- **THEN** the tiles and the table count and list their items only; the
  items of another person never show

#### Scenario: AC2 the tiles open the search

- **WHEN** the owner opens the tile "Your items" or "Past end of
  support"
- **THEN** the search opens with the same items

#### Scenario: AC3 recent changes open the history

- **WHEN** the owner opens an item of "Recent changes to your items"
- **THEN** the item page opens on its history

#### Scenario: AC4 empty states

- **WHEN** the sign-in is no person of Cairn, the person has no item,
  nothing needs an action, or no change is there
- **THEN** the block says so and gives the next step
