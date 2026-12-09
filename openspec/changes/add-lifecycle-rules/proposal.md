# Lifecycle rules, retired items and deleted items

## Why

Roadmap item 3.6 [State machine; Obsolescence flag; Archive mode]. Any change
of lifecycle was allowed, the lists showed retired items with the others, and a
deleted item could only be brought back with SQL. Decisions in
[ADR 0027](../../../docs/adr/0027-lifecycle-transitions-retired-and-deleted-items.md).

## What changes

- Migration 0031:
  - `metamodel.lifecycle_transition`: the allowed changes of lifecycle per class,
    inherited down the class tree (the nearest class with rules wins); a
    trigger refuses other changes (CMD01); changes of the rules are in the
    data model history
  - `lifecycle_state.is_obsolete` for Retired and Disposed
  - `cmdb.restore_ci`: restore a deleted item and the relationships deleted
    with it, as the caller; restoring needs the `delete` right
  - `cmdb.restore_rel`: restore one deleted relationship, as the caller,
    through the same checks as adding it, when both ends are live
  - the CSV dry run reports a refused change of lifecycle per row
- API: `GET /lifecycle-transitions`, `PUT /lifecycle-transitions/{code}`,
  `GET /classes/{code}/lifecycle-transitions`, `GET /deleted-cis`,
  `POST /cis/{ci_id}/restore`, `POST /relationships/{rel_id}/restore`;
  `include_obsolete` on `GET /cis` and
  `GET /reports/duplicates`; `is_obsolete` on the lifecycle states.
- Web UI: "Show retired items" on the list and in the relationship picker, a
  "Deleted items" page, a Restore
  action on the page of a deleted item, lifecycle choices that follow the
  rules in the item form, and a "Lifecycle" section on the data model page.

## Out of scope

- Actions on a transition (notifications, checks of attributes): with events,
  roadmap 7.2.
- An obsolescence rule per class (iTop): one flag per state is enough for now.
- A screen to restore a single relationship (the API does it), and deleting
  items for good.
