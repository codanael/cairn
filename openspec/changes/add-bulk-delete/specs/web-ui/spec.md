# Delta for web-ui

## ADDED Requirements

### Requirement: Delete items in bulk after a preview

For users who may delete items, the search page SHALL have a tick box on
each row, "Tick every item of this page", "Delete the ticked items (N)"
and "Delete all N results" (at most 2,000). They SHALL open the page
"Delete items", loaded on first use, in three steps: the items (also ids
pasted by the user), the preview (what the delete does; the items that
may not be deleted block "Continue"), and the delete with a required
reason and a button that names the count ("Delete 37 items"). When the
items changed since the preview, the page SHALL show the new preview and
say that nothing was deleted. Deleting one item from its page SHALL show
the same preview before the user confirms. The first download SHALL stay
under about 450 kB.

#### Scenario: AC7 tick, preview and delete

- **WHEN** a user ticks two results of a search, previews them and deletes
  them with a reason
- **THEN** the page shows the two items, then "2 items deleted.", and both
  are deleted in one change set with that reason

#### Scenario: AC8 the set changed

- **WHEN** another user deletes one of the items before the delete
- **THEN** the page says that nothing was deleted and shows the preview of
  the item that is left

#### Scenario: AC9 one item from its page

- **WHEN** a user asks to delete an item that is contained in an
  application
- **THEN** the confirmation shows the relationship and that one item
  depends on it, before the user confirms
