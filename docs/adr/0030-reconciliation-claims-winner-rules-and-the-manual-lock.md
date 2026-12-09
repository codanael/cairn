# ADR 0030: Reconciliation: claims, winner rules and the manual lock

- Status: proposed
- Date: 2026-12-09

## Context

Step 3 of phase 4 (roadmap 4.2, part 1). Several sources may give a value
for the same field of an item: vCenter, a finance file, a person. Cairn must
keep what each one says (the data model, principle 6), decide which value
wins, explain why, and never let a sync overwrite what a person typed unless
a rule says so. The apply step of a run (step 4) will write the claims of
sources; this step adds the claims, the rules, the lock of edits by hand and
the unlock.

Facts that shape the choices:

- No new SECURITY DEFINER function may be added (the tests hold exact lists).
- `tests/test_cmdb.py` pins the list of tables of the schema `cmdb`: new
  tables go in `recon`.
- Every write of an item already has a change set with an origin (`ui`,
  `api`, `csv`, `sync`, `job`, migration 0010).
- The CSV import writes up to 20,000 items in one statement.
- Reading by organization (ADR 0017) hides the versions of the history that
  were written while an item belonged to an organization the reader may not
  read.

## Decision

- **Claims** (`recon.ci_attr_claim`, migration 0034): one row per item,
  field and source, with the value as the item stores it (JSON null: the
  field is empty), when the source gave it, the run, and for edits by hand
  the actor and the change set. Fields: `name`, `lifecycle`,
  `organization`, `criticality`, `product_model`, `os_model`, and
  `attr:<code>` for attributes. The prefix `attr:` keeps attribute codes
  apart from the fields of the item, as the mapping does (ADR 0029). A claim
  also keeps the owner of the item when it was written. Identifiers are not
  claims: they add up (ADR 0029).
- **Relationship claims** (`recon.rel_claim`): the table exists; the apply
  step writes it. A relationship a person made is never removed by a sync.
- **The winner is computed, never stored.** The view `recon.claim_ranked`
  (security invoker) ranks the claims of each item and field: lowest
  priority first, then the newest claim, then the source code. The same
  claims always give the same winner, and it can always be explained.
- **"Which source wins" rules** (`recon.recon_rule`): a priority for a
  source on a field (or `*`) of a class and its subclasses. For one item,
  field and source the priority is the rule on the nearest class for that
  field, else the rule on the nearest class for `*`, else the priority of the
  source (`manual` 0, files 50, others 100). Priorities go from 0 to 1000:
  to put a source before edits by hand for a field, a rule gives `manual` a
  higher number (for example `manual` 200 for the CPU count of servers) or
  the source a number below the one of `manual`. Only administrators change
  the rules (`PUT /recon-rules`, the whole list); every change is in
  `recon.config_history` (kind `recon_rules`). Every role reads them.
- **Edits by hand are claims of `manual`: this is the lock.** Two statement
  triggers on `cmdb.ci` (`ci_9_claims_insert`, `ci_9_claims_update`, with
  transition tables) run as the caller. When the change set of the
  transaction has the origin `ui`, `api` or `csv`, each field the statement
  changed gets a claim of `manual` with its new value and the actor; a new
  item gets one for each field that has a value. No other field gets one. A
  `sync` or a `job` writes none (the engine writes its own claims). Because
  `manual` wins by default, the next sync does not change the field. There is
  no other lock flag. The CSV import (origin `csv`) counts as an edit by
  hand: the old import keeps working as today.
  - One statement trigger, not a row trigger: the CSV import of 20,000 rows
    writes its claims in one set-based insert.
  - `PATCH /cis` is not changed: the triggers see every write. The CSV
    import checks the same rule in its analysis step (see below).
- **A field a source manages is refused to an edit by hand.** When a source
  that claims the field of that item ranks before `manual` for it, a change
  of the field by hand answers 422 (CMD01, "the field "CPU count" is managed
  by the source vCenter DC1"). Otherwise the item would show a value that is
  not the winner. A rule alone, without a claim of the source on that item,
  refuses nothing. The CSV import (`cmdb.import_cis`, rewritten from
  migration 0031) checks the same rule for all its rows in one statement
  (`recon.import_cis_managed`): such a row is an error of its line, in the
  preview too, so the preview shows what the apply would refuse.
- **Unlock** (`DELETE /cis/{ci_id}/claims/{attr}`): one statement
  (`recon.unlock_claim`) removes the manual claim, computes the next winner
  and, when its value differs, writes it to the item as the caller: the
  class right `update`, the write scope and every trigger of `cmdb.ci`
  apply (a value the item cannot take answers 422 and nothing changes). That
  write gets no manual claim (a transaction setting names the field the
  unlock writes). Without another claim, the item keeps its value. 404 when
  the field is not set by hand. When the next winner is a claim the caller
  may not read (written while the item belonged to an organization they may
  not read), the unlock answers 403 (CMD03) and nothing changes: writing it
  would show them the hidden value, and skipping it would change the
  winner. The answer says nothing of that value. A person who may read the
  former organization can unlock the field.
- **The explain panel data** (`GET /cis/{ci_id}/sources`): for each field
  the value of the item, the winner, every claim with its priority, the rule
  that gave it and why it lost ("priority 100 against 0 (rule on class
  Server)"), who set it by hand and when, and whether the winning value is
  not on the item yet; then the records of the sources linked to the item
  with their payload (only those of sources whose runs the caller may read,
  ADR 0028); and whether the caller may unlock. The page comes in step 5;
  this step has the API and the page "Which source wins".
- **Who reads what.** A claim is read with its item (row level security
  through `cmdb.ci`, as `cmdb.ci_identifier`). The value, time and actor of a
  claim written while the item belonged to an organization the reader may
  not read are not shown (`hidden`), as the versions of the history. Rules
  hold no data of an organization.
- **Items written before this migration (owner question 3).** The migration
  gives a manual claim to each field whose last change in `cmdb.ci_history`
  came from a person (origin `ui`, `api`, `csv`), with that change's actor
  and time. A change set without an origin (written before migration 0010
  added it) counts as made by a person too, unless its actor is Cairn itself
  (`cairn`, or a name that starts with `cairn-`, such as `cairn-migrate`):
  before 0010 there were no syncs, so these changes were made by people. A
  field that was empty when the item was created and never changed gets
  none. Other fields (last changed by a sync or a job) have no claim: the
  first source that claims them wins. The demo data is loaded with the
  origin `api`, so its fields are set by hand.
- **Step 4 (the apply step) must lock the item row before it writes
  claims.** The lock check of an edit by hand reads the claims of the item
  in the trigger, as the caller; the apply step writes claims of sources.
  Without a lock on the same row, a sync and an edit by hand at the same time
  could each miss the claim of the other: the edit would pass a field the
  sync is about to manage, or the sync would write a value over a fresh
  edit. The apply step takes `select ... for update` on the `cmdb.ci` rows it
  writes (in a fixed order, by id, to avoid deadlocks) before it writes
  their claims; an edit by hand already holds that row lock, as `unlock_claim`
  does.

## Consequences

- Cost (large seed, PostgreSQL 16 on a laptop,
  `tests/test_recon_claims_scale.py`): a write of one item by hand costs
  about the same with and without the triggers (1.6 to 2.5 ms, the
  difference is below the noise of 100 writes, under 1 ms); 2,000 items in
  one statement take 3.7 s with the claims and 3.3 s without (about 0.2 ms
  per item); 2,000 items changed in one statement by a sync (origin `sync`,
  no claim written) take 3.9 s with the triggers and 3.5 s without (the
  transition tables are filled even when no claim is written); the backfill writes 37,000 claims in 1.7 s; the explain panel
  of a server takes 6 to 7 ms, as a trusted and as a scoped caller. The
  function that gives a priority says it returns one row (`rows 1`): with
  the default estimate, the planner turned on JIT compilation for the
  explain panel (0.7 s).
- A new item made by a person locks every field it has, also the lifecycle
  it got by default. A source changes such a field only after an unlock, or
  with a rule that puts it before edits by hand.
- A change of the rules that puts a source before edits by hand makes items
  show values that are not the winner until the next run of the source
  writes them (step 4); the panel says `differs`. An unlock writes the
  winner at once.
- A CSV import that changes a field a source manages shows that row as an
  error in the preview; the apply then fails as a whole (422), as with any
  other row error.
- Edits by hand that clear a field keep a claim of the empty value: the
  field stays empty until an unlock.
- Undo: drop the two triggers on `cmdb.ci`, the view, the three tables and
  the functions of migration 0034. Items do not change.
