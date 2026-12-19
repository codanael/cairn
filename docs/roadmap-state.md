# Roadmap state

This file replaces the long memory of the Cowork threads. Every session reads it first.
Update it at the end of each step (the `feature-step` skill does it).
The full plan is in [roadmap.md](roadmap.md). Last update: 2026-12-19. `(?)` means "not sure, ask the owner".

## Current phase

Phase 9 - usability first (owner, 2026-12-18). p9s1, p9s2 and p9s3 are done. p9s4 and p9s19 are in progress. The plan is in
[phase9-usability.md](design/phase9-usability.md). It comes before the rest of phases 7 and 8.

Phase 7 - steps 1 to 10, 13 and 14 are on `main`. The plan of steps 11 to 15 is in
[phase7-steps-11-15.md](design/phase7-steps-11-15.md).

Phases 4 and 5 are marked done in `docs/roadmap.md`. The items of phases 0 to 3, 6 and 8 look done too (?).

## Steps

Order of the next steps: p9s4 and p9s19 (at the same time), p9s5, then the order in the plan. French (p7s11, p7s12) waits for the new
screens, and the user guides (p7s15) are on hold. The first on-premises installation is expected by March 2027: see
"Before the first installation".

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
| p7s13 | done | #229, #230, #231 | existing Keycloak as settings; operator guide; restore and load tests |
| p7s14 | done | #228 | metrics, alerts, NetworkPolicy (off by default, not tried on a real cluster); Helm is in the check image (#227) |
| p7s15 | on hold | | user guide: the product will still change a lot (owner, 2026-12-18) |
| p9s1 | done | #234, #236, #238 | fixes before the first installation, three parts |
| p9s2 | done | #249, #250 | Part 1: seed and report. Part 2: CVE list, SPOF report (233 s to about 8 s), software list fixed. Datacenter walk still 1 to 2 s, see docs/sizing.md |
| p9s3 | done | #252 | review and mock-ups; the owner answered "All as recommended" on 2026-12-19 |
| p9s4 | in progress | | three parts: (1) pages for `relationships` and `impact`, (2) the short first view and "Print everything", (3) tabs without a flash |
| p9s19 | in progress | `perf/p9s19-walk` | migration 0092: datacenter impact 2.1 s to 1.3 s, graph 1.4 s to 0.7 s, single points of failure 8 s to 1.9 s. Left, after p9s4 part 1: counts and criticality without paths (0.6 s, goal 0.3 s), then a cheaper `ha_eval` |
| p9s5 to p9s18 | open | | usability, see [phase9-usability.md](design/phase9-usability.md) |
| Connector lab | done | #205 | outside phase 7; three follow-up tasks are open in the openspec change `add-connector-lab` |

## Open decisions

- How many people per persona. Known: most are product owners (owner, 2026-12-18).

## Before the first installation

Found in step 13. Step p9s1 takes the `analyze` problem, the slow report and the impact of a datacenter. The others are
not in a step yet:

- Try an install, an upgrade, a restore and the network policy on a real cluster, and sign-in with the company
  Keycloak. All of it is tested only in parts, or with fake tools.
- Done in p9s1 (migration 0089): jobs run `analyze` after a large change (not the CSV import by the API, not a
  restore); the report of single points of failure takes about 3 s (was 8 s); the item page asks `/impact` with
  `summary=true` (0.2 s and 600 bytes for a datacenter, was 1.2 s and 1.4 MB). With the refresh the CVE list had 0 errors after
  a large import (300 users, p95 326 ms); without it, 1,385 errors (p95 56 s).
  See [sizing.md](sizing.md).
- Retention changes only in SQL, and several settings have no chart value ([operations.md](operations.md)).
- Older settings of the OpenShift deploy script reach Helm without a character check.
- `make check` runs neither ruff nor mypy on `scripts/`: the owner decides, it needs a change of the `Makefile`.

## Known problems

- `test_a_wrong_secret_name_is_a_clear_error_without_any_secret` (`tests/test_notify_webhooks.py`) failed once in CI
  (PR #217, 2026-12-18): a log record was written but did not reach the OpenTelemetry exporter. Not reproduced in over
  70 runs, cause unknown. The owner allowed PR #217 to go on. If it fails again, the message of the test shows the
  handlers, loggers and threads: find the cause then, do not rerun.
