# Delta for web-ui

## ADDED Requirements

### Requirement: Change items in bulk after a preview

For users who may change items, the search page SHALL have "Change the
ticked items (N)" and "Change all N results" (at most 2,000). They SHALL
open the page "Change items", loaded on first use, in three steps: the
items and the fields to change with their new values, the preview (the
items that change from what to what, the items refused with the reason,
which block "Continue", and the lock warning), and the change with a
required reason and a button that names the count ("Change 37 items").
When the items changed since the preview, the page SHALL show the new
preview and say that nothing was changed. The first download SHALL stay
under about 450 kB.

#### Scenario: AC8 tick, choose, preview and change

- **WHEN** a user ticks two results, chooses a new criticality, previews
  and changes them with a reason
- **THEN** the page shows the two items and the lock warning, then
  "2 items changed.", and both are changed in one change set with that
  reason

#### Scenario: AC9 a refused item

- **WHEN** a user changes every result of a search and the rules refuse
  the lifecycle change of one item
- **THEN** the preview names the item with the reason, and "Continue" is
  disabled

#### Scenario: AC10 the set changed

- **WHEN** another user deletes one of the items before the change
- **THEN** the page says that nothing was changed and shows the preview
  of the item that is left
