# ADR 0027: Lifecycle transitions, retired items hidden by default, and restore of deleted items

- Status: proposed
- Date: 2026-12-09

## Context

Roadmap item 3.6 closes three gaps of the iTop comparison: a state machine
("allowed transitions"), the obsolescence flag (old items hidden by default)
and the archive mode (a view of deleted items). Until now any change of
lifecycle was allowed, the lists showed retired items with the others, and a
deleted item could only be brought back with SQL. Four choices are hard to
change later: where the rules live and how a class inherits them, which
states count as "retired", what a restore must check again, and which right
it needs.

## Decision

- **Transitions are data of the metamodel.** `metamodel.lifecycle_transition`
  (migration 0031) holds, per class, the allowed changes `from -> to`. It is
  in the schema `metamodel`, next to `metamodel.history`, not in `cmdb`:
  it holds rules of the data model, not items. The functions that read it
  stay in `cmdb`. The rules of a class hold for its subclasses, unless a
  subclass has rules of its own: the nearest class with rules wins, and its
  whole list replaces the lists above (no merge, so a rule is read in one
  place). Rules on the root class `ci` are the global default. A class whose branch has no rules
  allows every change, as before, so nothing changes until an administrator
  adds rules; no rule is seeded, as tests and imports change states freely.
  - The trigger `ci_1_transition` refuses any other change with CMD01 (422),
    for every writer: the API, the CSV import, SQL. The message names the
    states the item may go to. A new item may start in any state (sources
    and imports create items in the state they are in), and keeping the
    state is always allowed. The CSV dry run reports a refused change as an
    error of the row.
  - Only administrators change the rules (CMD03), through
    `PUT /lifecycle-transitions/{class}` with the whole list of the class
    (an empty list removes it). Each added or removed transition is a row of
    `metamodel.history` (kind `lifecycle_transition`), which raises the
    metamodel version. The changes of lifecycle of an item are already in
    its own history.
  - No action runs on a transition (iTop has some). That would be a
    trigger or a job per rule; it can come with events (roadmap 7.2).
  - The rules are read when a write runs: a change of the rules applies to
    the writes that start after it.
- **"Retired" is a flag of the lifecycle state.** `lifecycle_state.is_obsolete`
  is true for Retired and Disposed. iTop has a rule per class; one flag per
  state is enough for the states Cairn has, and stays data. An obsolete item
  stays live: it keeps its values under the uniqueness rules (ADR 0024), its
  relationships, its history and its page.
  - `GET /cis` (the list, the search, and the pickers that use it) and
    `GET /reports/duplicates` leave obsolete items out unless
    `include_obsolete=true`. The end-of-support report already left Retired
    and Disposed out; it now reads the flag. Impact and the HA evaluation
    already ignore items that are not operational.
  - This changes the default of an existing API. No existing test pinned the
    old default, no demo item is retired, and a client that needs every item
    sends `include_obsolete=true`. The relationships of an item, the location
    tree, groups and subnets still show retired items: they describe one item.
- **Deleted items: a list and a restore, as the caller.** `GET /deleted-cis`
  lists the deleted items the caller may read (row level security), the
  latest first, with who deleted them and why (from the version that deleted
  them). `POST /cis/{id}/restore` calls `cmdb.restore_ci`, a function that
  runs as the caller (no SECURITY DEFINER: the list of those is reviewed):
  - **Right:** restoring needs the `delete` right on the class, the right that
    took the item away (`rights.trg_ci_rights`), and write access to its
    organization (migration 0015). The owner must still be active.
  - **Uniqueness:** a deleted item gives its values back (ADR 0024). On
    restore the trigger of migration 0022 takes them again; a value another
    item holds now is refused with CMD05 (409) and nothing is restored. This
    keeps both rules of ADR 0024 true: retired items keep their values,
    deleted items free them.
  - **Attributes:** they are checked again, as on every write (a type or a
    required attribute changed since the delete gives 422).
  - **Relationships:** those deleted with the item (same `deleted_at`, written
    by the delete cascade) whose other end is live come back one by one,
    each through the relationship rules (class pair, most targets,
    symmetric pairs, subnets, racks) and the `link` right. The other end is
    locked before it is read, so it cannot be deleted at the same time. One
    that a rule or the rights refuse now, or whose other end is deleted,
    stays deleted and is listed with the reason; the item is restored
    anyway, so a single conflict does not block it. Relationships deleted
    before stay deleted.
  - **One relationship:** `POST /relationships/{id}/restore`
    (`cmdb.restore_rel`, as the caller) brings one deleted relationship
    back, through the same triggers as adding it (the `link` right, the write
    scope, the relationship rules, the unique index of live relationships).
    Both ends must be live (422 otherwise); they are locked first. So a
    relationship that a restore left deleted is never lost: each one listed
    in the restore result can come back later, once the reason is gone.
  - **Tenancy:** a relationship to an item the caller may not read is not
    restored and not named (the delete cascade, a SECURITY DEFINER trigger,
    deleted it); restoring it alone answers 404, as an unknown id. Someone
    who reads both ends (an administrator) finds it in the history of the
    item and restores it with `POST /relationships/{id}/restore`.
- **UI.** The list has "Show retired items" (`?retired=show`); so does the
  picker of "Add a relationship", so a link to a retired item stays possible. A "Deleted
  items" page (main bundle, no new chunk) is linked from the list for those
  who may delete. The page of a deleted item has "Restore" with a
  confirmation and lists the relationships that did not come back. The item
  form offers only the states the rules allow. The data model page shows the
  rules of a class (its own or inherited) and lets an administrator set them.

## Consequences

- Rules on a class with many items take effect at once for later writes;
  items already in a state the rules do not reach stay there until someone
  moves them along an allowed path.
- A sync (phase 4) that must follow a source's state may meet a refused
  transition. Reconciliation will decide whether it bypasses the rules, as a
  trusted writer, or reports them.
- The list of CIs pays a filter on the lifecycle (a hashed subplan on 7
  states); on the large seed the list and the search stay within their
  time limits (`tests/test_tenancy_rls.py`, `tests/test_ui_backend.py`).
- An item whose class has since got a required attribute cannot be restored
  until an administrator makes it optional again: the message says which
  attribute.
- A relationship to an item of another organization, deleted with the item,
  is restored only by someone who reads both ends, one by one with
  `POST /relationships/{id}/restore`. The restore result of the item does not
  name it (no leak), so that person finds it in the history of the item.
