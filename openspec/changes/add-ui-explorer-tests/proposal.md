# An exploratory no-surprises pass over the UI

## Why

[docs/research/ui-testing/notes-faster-ui-testing.md](../../../docs/research/ui-testing/notes-faster-ui-testing.md)
(the Bombadil talk): example-based tests guard the happy paths, and a cheap
layer of "doesn't crash"-style properties catches what nobody thought of.
Cairn's ~216 e2e tests are all example-based; nothing checks the invariants
that should hold on *any* page of the app.

## What changes

- `tests/test_e2e_explorer.py` (new; the test directory stays append-only,
  no existing test is touched): a seeded, weighted random walk of the built
  UI on the demo estate — same-origin links, search fields, visible buttons —
  checking after every step that the UI gives no surprises: no console
  errors, no uncaught exceptions, no 5xx answer, every page has a title, no
  broken image, no `[object Object]` dump. The walk counts actions, not time
  ([docs/testing.md](../../../docs/testing.md) §3), is seeded so a failure
  replays exactly, and records its trace with the violation.
- The `e2e` CI job picks the file up by itself (`ci/e2e` runs every
  `tests/test_e2e_*.py`); no CI change.

## Out of scope

- Temporal invariants (a save resolves to success or a controlled error).
- Bombadil itself, an LLM in the loop, learning-based action weights
  ([application-to-cairn.md](../../../docs/research/ui-testing/application-to-cairn.md)).
- The existing e2e tests, the check image and the CI job stay as they are.
