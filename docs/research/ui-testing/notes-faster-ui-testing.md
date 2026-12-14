# Faster UI testing — extracted notes

Source: "100x Faster UI Testing? Property-Based Testing with Bombadil
(Antithesis)" — Boundary, *AI That Works* podcast, with Oscar (engineer at
Antithesis), Vaibhav Gupta (Boundary) and Dex Horthy (Factory), published
2026-12-11. Video: <https://www.youtube.com/watch?v=u5QP7pgu1QY>.

## The core claim: speed is the feature

- Web/UI testing is "the slowest thing in everybody's CI" — you wait on
  network loads, then on decision making. Dex: "Speed is the magical answer."
- Speed is **not** a party trick: it directly translates into bug-finding
  capability. Antithesis measured this — Bombadil went from ~1 action/second
  when it started (a year before the episode) to orders of magnitude faster,
  and effectiveness scaled with it. More tests per unit time → more states
  explored → more bugs found.
- For AI-driven "software factories" the argument sharpens: a verification
  loop that is slow is time not spent generating code — the factory loses
  yield. If you want a *fast* UI testing framework you cannot just put an LLM
  in the loop; you need deterministic, weighted traversal (analogy: high
  frequency trading — time spent on compute is time not making money).

## Why traditional UI tests are slow *and* weak

- Example-based tests (Selenium/WebDriver/Cypress/Playwright) are tied to
  the implementation → brittle; every app change forces test changes.
- They only cover scenarios developers thought of. UIs are effectively
  infinite state machines: any click anywhere, any character typed anytime,
  and timing matters. Users will do far more than anyone imagined and land in
  states nobody tested.
- Agentic/AI browser testing (prompt in, agent loop with DOM reads + action
  tools) removes some brittleness but doesn't give full confidence, and an
  LLM in the loop is slow. The hosts' team gave up on UI tests entirely and
  guarantees everything in the UI is reachable via API/CLI instead.
- Example-based tests still have value for business happy paths ("customer
  gets through checkout, we get our money"); property-based exploration
  covers the huge space nobody thought of.

## Property-based testing for UIs (Bombadil)

Two-axis framing: example-based ↔ property-based on one axis; unit /
integration / E2E on the other. Bombadil lives in the underexplored corner:
**end-to-end properties**.

The exploration loop (no LLM at runtime — that's what keeps it fast):

1. **Read current state** from the page.
2. **Evaluate properties**, collecting violations.
3. **Decide and perform next action** (from weighted action generators).
4. **Wait for next state**, loop.

Key concepts:

- **Specifications** are TypeScript modules defining *extractors* — functions
  that read state from the page. Built-ins cover clickable things, links,
  buttons, scrollable surfaces, console errors, cookies; custom extractors
  can pull higher-level data (dashboard rows, leaked `[object Object]`
  strings, etc.). Extractors are like Playwright's data-extraction code, but
  formalized — and that formalization buys performance.
- **You can run with zero spec**: defaults include "doesn't crash" style
  properties (no unexpected HTTP 4xx/5xx, no uncaught JS exceptions, no
  console errors) — the UI equivalent of fuzzing's "doesn't crash" property.
- **Properties** are mostly invariants (safety properties, `always`
  operator), but the language is **temporal logic**: "if X holds now, the
  next state must satisfy Y" or "eventually Z within N states". Example:
  clicking a button must show a loading indicator that eventually resolves
  to success or a controlled error, within 1 second. Example invariants:
  every page has a title, no broken images, no junk text.
- **Shrinking**: when a property is violated, Bombadil shrinks the
  reproduction to the minimal action sequence (like PBT frameworks shrinking
  inputs; there's a `shrink` command).
- **Violations are inspectable**: a local inspect server serves a timeline
  UI where you drag to the violation and see the exact states (demo found a
  "copy prompt" button that showed no loader).
- **Action generators with weights**: instead of pure uniform random pick
  (which works surprisingly well), you can weight actions — e.g. 10× more
  likely to fill/submit a form than click home or an external Discord link;
  a general rule: prefer same-domain links over external ones.

## The hard problem: making random walks go deep

- Blind random walk gets stuck: exponentially unlikely to fill a whole form
  and hit submit before a destructive action resets progress; agents keep
  re-filling the same three fields and never submit.
- Current workaround: **guarded custom action generators** — once on a form,
  only run form-filling/submission actions, don't wander into nav links.
  Effective but annoying to write per-app (the web is the worst case: nav
  links are always there).
- What Antithesis is building (announced, not shipped at episode time):
  **targeted property-based testing**. Record all traces from prior runs,
  upload them to a model/service, give it a **goal**, and it returns per-state
  action weights that guide the walk instead of random. Same execution speed
  as random walk (weights are cheap; no LLM per step). Goals:
  - exploratory: find more URLs, more executed JS code, new state values;
  - targeted: exercise a specific function (e.g. the one a PR diff touched),
    hit a URL, reproduce an old bug → **regression testing for free**;
  - maximize a value.
- Also mentioned: **swarm testing** (run many parallel explorers) as an
  existing simple answer to depth problems.
- Oscar experimented with putting LLMs in the decision loop: they can be
  guided toward useful goals, but plain random walks beat them, and targeted
  quick walks beat random walks. So: learn offline, execute deterministically
  fast.

## Fuzzing as context

- Fuzzing ≈ property-based testing where the property is "doesn't crash" and
  inputs are random bytes. Its specialness: the property is universal, so
  tooling is hugely mature — coverage-guided mutation (instrument compiled
  code, hill-climb toward new coverage), sanitizers. The UI space hasn't
  received that level of investment; coverage guidance is exactly what the
  targeted-weights work is trying to imitate for UIs.

## Practical takeaways for a project like Cairn

- Keep example-based E2E tests only for the business happy paths; they encode
  intent worth guarding.
- For everything else, consider property/exploration testing: cheap default
  properties (no console errors, no unhandled exceptions, no 5xx, every page
  has a title, no broken images, no `[object Object]` leaks) catch a lot
  with zero spec writing.
- Encode temporal/UI-contract properties (click → spinner → resolved-or-
  controlled-error within a bound) as invariants rather than scripted steps —
  they survive redesigns better than selectors.
- Weight actions toward state-changing, same-domain interactions; guard form
  generators so the explorer actually submits forms.
- If UI tests are slow in CI, the fix isn't a faster browser driver — it's
  more actions per second via deterministic, weighted exploration.
- Bombadil (open source, Antithesis): browser driver today, first-class
  terminal-UI support, experimental macOS/Linux/Wayland GUI drivers. Can also
  run as a workload inside Antithesis's deterministic simulation platform.
