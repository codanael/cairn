# Applying "faster UI testing" ideas to Cairn's e2e suite

Input: `notes-faster-ui-testing.md` (Bombadil / Antithesis talk). This note
maps its advice
onto what the repo has today. Nothing here is decided: a new dependency or a
new CI job needs an openspec change and the owner's approval (ADR 0004,
CONSTITUTION rule 4 — CI is protected).

## What Cairn has today

- ~70 `tests/test_e2e_*.py` files, ~216 test functions, all **example-based**
  Playwright (Python) driven by pytest: role/label selectors, explicit steps
  (`docs/e2e-ui-test-plan.md`, ADR 0009).
- The browser comes from the pinned official Playwright image, run by
  `ci/e2e` in a separate CI job; `make check` skips e2e.
- A network guard already exists: the `page` fixture routes and **aborts any
  request outside the app origin** (`tests/test_e2e_ui.py`). That is exactly
  the "prefer same-domain actions" rule from the video, enforced hard.
- Test rules from `AGENTS.md` / `docs/testing.md`: no sleeps, count work not
  wall-clock, keep tests under ~30 s, a flaky test is a bug.

## Where the video's advice lands

1. **Keep the example-based suite as it is.** The video's position: scripted
   tests still own the business happy paths (list, search, open CI, create,
   edit, import). Cairn's suite is exactly that; it is not brittle-by-accident
   but selector-disciplined (roles and labels, not CSS), and it is the merge
   gate. No replacement, no rewrite.

2. **Add a cheap "no surprises" property layer on top of every e2e page
   visit — the biggest, cheapest win.** Bombadil's zero-spec defaults map
   directly onto Cairn and need no new dependency, only fixture code:
   - no console errors and no uncaught exceptions;
   - no HTTP 5xx (and no unexpected 4xx) in any response — the existing
     route interception is the natural hook, it already sees every request;
   - every page has a non-empty title;
   - no broken images;
   - no `[object Object]` / leaked template strings in visible text (the
     video's custom extractor; relevant because Cairn renders arbitrary CI
     attribute JSON).
   Enforce in the shared `page` fixture so all 216 existing tests inherit it
   for free. This is the "doesn't crash" fuzzing property applied to the UI.

3. **Temporal properties where Cairn has UI contracts.** The video's
   "click → spinner → resolved-or-controlled-error within a bound" maps to
   conventions Cairn already has (quiet screens, controlled error states):
   - after save/import/delete, the UI reaches either the updated state or a
     visible controlled error — never a stuck pending state;
   - after any successful edit, the item's history grows (the CMDB principle
     "history is never lost" expressed at the UI level);
   - navigation never loses the selected CI.
   These are invariants an explorer checks after every step; as scripted
   assertions they would double the suite, so they belong to an explorer.

4. **A small deterministic explorer instead of adopting Bombadil wholesale.**
   The video's core mechanic is LLM-free and fast: loop { extract state →
   evaluate properties → pick a weighted action → wait }. Cairn's UI is a
   modest surface (list, search, detail, edit forms, import) and already
   serves everything under one origin, so a ~few-hundred-line Playwright
   Python explorer fits the existing stack, the "count work" testing rule
   (bound the walk by action count, not wall-clock), and the on-prem rule.
   Actions weighted toward same-origin links and toward completing forms
   (the video's form-guarding problem: fill all fields, then submit).
   Fixed seed, recorded action trace, `shrink`-style minimization of any
   violation — that keeps "a flaky test is a bug" true: every failure
   reproduces from the trace.

5. **Explorer findings become example-based tests — regression testing for
   free.** The video's targeted/PBT workflow ends in the same place: when the
   explorer finds a violation, shrink it to the minimal action sequence and
   bake it into the deterministic suite as one more `test_e2e_*.py`. The
   explorer hunts; the suite guards.

6. **CI shape.** The explorer belongs in the existing `e2e` job (same browser
   image, same network namespace), as a bounded additional step — not in
   `make check`. Speed argument from the video: more actions per second is
   the bug-finding rate, so the explorer must stay headless and must not add
   per-step LLM calls.

## What we deliberately do not take

- **Bombadil itself as a dependency (for now).** It is TypeScript/Node and
  would add a second test stack next to pytest; its npm packaging is already
  mirrored for the Playwright browser server, so it is *possible*, but the
  in-house explorer over the existing fixtures is smaller. If the explorer
  proves out and Bombadil's drivers (terminal UI, Wayland) become interesting,
  revisit with an ADR.
- **LLMs in the exploration loop.** The video's own experiment: random/weighted
  walks beat LLM-guided ones on speed, and speed is the point.
- **Learning-based weight models (Antithesis's "targeted PBT", unreleased at
  the time of the talk).** The deterministic version — weight forms over nav,
  guard nav while a form is open — covers the same failure mode today.

## Suggested next step

An openspec change (`add-ui-explorer-tests`): the no-surprises fixture layer
first (item 2 — pure win, no new moving parts), then the bounded explorer with
the temporal invariants from item 3, gated behind the e2e CI job.
