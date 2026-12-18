# Roadmap state

This file replaces the long memory of the Cowork threads. Every session reads it first.
Update it at the end of each step (the `feature-step` skill does it).
The full plan is in [roadmap.md](roadmap.md). Last update: 2026-12-18. `(?)` means "not sure, ask the owner".

## Current phase

Phase 7 - collaboration and notifications. Steps 1 to 10 and 14 are on `main`. The plan of steps 11 to 15 is in
[phase7-steps-11-15.md](design/phase7-steps-11-15.md).

Phases 4 and 5 are marked done in `docs/roadmap.md`. The items of phases 0 to 3, 6 and 8 look done too (?).

## Steps

Order of the next steps: p7s13, p7s11, p7s12, p7s15. Step 13 goes first because the first on-premises
installation is expected by March 2027.

| Step | Status | Branch / PR | Notes |
|------|--------|-------------|-------|
| UX plan U1 to U17 | done | last: #198 | on `main` |
| UX plan U18 | done | #199 | organization scope in the top bar |
| UX plan U19 | done | #209 | role `operator`, migration 0078; taken out of `claude/wip-u19-phase7` |
| p7s1 | done | #210 | notes and web links, migration 0079 |
| p7s2 | done | #214 | files on an item, migration 0080 |
| p7s3 | done | #215 | ticket links, migration 0081 |
| p7s4 | done | #216 | events from history, migration 0082 |
| p7s5 | done | #217 | outbound guard, signed webhooks, migration 0083 |
| p7s6 | done | #220 | triggers, migration 0084 |
| p7s7 | done | #221 | the bell, migration 0085 |
| p7s8 | done | #223 | email, migration 0086 |
| p7s9 | done | #224 | mentions, migration 0087 |
| p7s10 | done | #225 | alerts before a date, migration 0088 |
| p7s11 | open | | French: set-up, shell, glossary |
| p7s12 | open | | French: all pages; needs the glossary approved by the owner |
| p7s13 | in progress | `feat/p7s13-operator-guide`, `feat/p7s13-restore-load` | two parts: operator guide; restore and load tests. The company Keycloak waits for the owner's answers |
| p7s14 | done | #228 | metrics, alerts, NetworkPolicy (off by default, not tried on a real cluster); Helm is in the check image (#227) |
| p7s15 | open | | user guide in English and French |
| Connector lab | done | #205 | outside phase 7; three follow-up tasks are open in the openspec change `add-connector-lab` |

## Open decisions

- Company Keycloak (before p7s13): address, realm, groups, certificate authority.
- How the 50 to 300 people split between personas.
- Issue #12: may product owners only edit the applications they own? (roadmap 2.4)
- Issue #9: the protected paths (`needs-human`).

## Known problems

- `test_a_wrong_secret_name_is_a_clear_error_without_any_secret` (`tests/test_notify_webhooks.py`) failed once in CI
  (PR #217, 2026-12-18): a log record was written but did not reach the OpenTelemetry exporter. Not reproduced in over
  70 runs, cause unknown. The owner allowed PR #217 to go on. If it fails again, the message of the test shows the
  handlers, loggers and threads: find the cause then, do not rerun.
