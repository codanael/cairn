# Roadmap state

This file replaces the long memory of the Cowork threads. Every session reads it first.
Update it at the end of each step (the `feature-step` skill does it).
The full plan is in [roadmap.md](roadmap.md). Last update: 2026-12-18. `(?)` means "not sure, ask the owner".

## Current phase

Phase 7 - collaboration and notifications. No design file in the repository (?): the steps below come from
`docs/roadmap.md` on the branch `claude/wip-u19-phase7`.

Phases 4 and 5 are marked done in `docs/roadmap.md`. The items of phases 0 to 3, 6 and 8 look done too (?).

## Steps

Steps 1 to 9 are built on the branch `claude/wip-u19-phase7`. They go to `main` in order, one PR per step.
Step 10 is being finished on `feat/p7s10-date-alerts`.

| Step | Status | Branch / PR | Notes |
|------|--------|-------------|-------|
| UX plan U1 to U17 | done | last: #198 | on `main` |
| UX plan U18 | done | #199 | organization scope in the top bar |
| UX plan U19 | done | #209 | role `operator`, migration 0078; taken out of `claude/wip-u19-phase7` |
| p7s1 | done | #210 | notes and web links, migration 0079 |
| p7s2 | done | #214 | files on an item, migration 0080 |
| p7s3 | done | #215 | ticket links, migration 0081 |
| p7s4 | done | #216 | events from history, migration 0082 |
| p7s5 | in review | `feat/p7s5-webhooks` | outbound guard, signed webhooks, migration 0083 |
| p7s6 | built, not merged | `claude/wip-u19-phase7` | triggers, migration 0084 |
| p7s7 | built, not merged | `claude/wip-u19-phase7` | the bell, migration 0085 |
| p7s8 | built, not merged | `claude/wip-u19-phase7` | email, migration 0086 |
| p7s9 | built, not merged | `claude/wip-u19-phase7` | mentions, migration 0087 |
| p7s10 | started | `claude/wip-u19-phase7` | alerts before a date; half done, not reviewed, migration 0088 is a draft |
| p7s11 to p7s15 | open | | French, docs and operations; the content of each step is not written down (?) |
| Connector lab | done | #205 | outside phase 7; three follow-up tasks are open in the openspec change `add-connector-lab` |

## Open decisions

- What steps 11 to 15 hold: only "French, docs and operations" is written down.

## Known problems

- `test_a_wrong_secret_name_is_a_clear_error_without_any_secret` (`tests/test_notify_webhooks.py`) failed once in CI
  (PR #217, 2026-12-18): a log record was written but did not reach the OpenTelemetry exporter. Not reproduced in over
  70 runs, cause unknown. The owner allowed PR #217 to go on. If it fails again, the message of the test shows the
  handlers, loggers and threads: find the cause then, do not rerun.
