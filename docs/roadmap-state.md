# Roadmap state

This file replaces the long memory of the Cowork threads. Every session reads it first.
Update it at the end of each step (the `feature-step` skill does it).
The full plan is in [roadmap.md](roadmap.md). Last update: 2026-12-18. `(?)` means "not sure, ask the owner".

## Current phase

Phase 7 - collaboration and notifications. No design file in the repository (?): the steps below come from
`docs/roadmap.md` on the branch `claude/wip-u19-phase7`.

Phases 4 and 5 are marked done in `docs/roadmap.md`. The items of phases 0 to 3, 6 and 8 look done too (?).

## Steps

Nothing of phase 7 is on `main`. All of it is on the remote branch `claude/wip-u19-phase7`, with no PR.
It waits for U18, then U19.

| Step | Status | Branch / PR | Notes |
|------|--------|-------------|-------|
| UX plan U1 to U17 | done | last: #198 | on `main` |
| UX plan U18 | open | #199 | organization scope in the top bar; checks green, auto-merge off |
| UX plan U19 | built, not merged | `claude/wip-u19-phase7` | role `operator`, migration 0078 |
| p7s1 | built, not merged | `claude/wip-u19-phase7` | notes and web links, migration 0079 |
| p7s2 | built, not merged | `claude/wip-u19-phase7` | files on an item, migration 0080 |
| p7s3 | built, not merged | `claude/wip-u19-phase7` | ticket links, migration 0081 |
| p7s4 | built, not merged | `claude/wip-u19-phase7` | events from history, migration 0082 |
| p7s5 | built, not merged | `claude/wip-u19-phase7` | outbound guard, signed webhooks, migration 0083 |
| p7s6 | built, not merged | `claude/wip-u19-phase7` | triggers, migration 0084 |
| p7s7 | built, not merged | `claude/wip-u19-phase7` | the bell, migration 0085 |
| p7s8 | built, not merged | `claude/wip-u19-phase7` | email, migration 0086 |
| p7s9 | built, not merged | `claude/wip-u19-phase7` | mentions, migration 0087 |
| p7s10 | started | `claude/wip-u19-phase7` | alerts before a date; half done, not reviewed, migration 0088 is a draft |
| p7s11 to p7s15 | open | | French, docs and operations; the content of each step is not written down (?) |
| Connector lab | done | #205 | outside phase 7; three follow-up tasks are open in the openspec change `add-connector-lab` |

## Open decisions

- Merge #199 (U18)? The rest of the queue waits for it.
- How to split `claude/wip-u19-phase7` into PRs: one per step, or fewer (?)

## Known problems

- (none known)
