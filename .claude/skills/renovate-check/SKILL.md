---
name: renovate-check
description: Check open Renovate PRs, fix the ones whose CI fails, and make sure auto-merge is on. Use for the daily dependency check.
---

# Renovate check

1. List open PRs by Renovate: `gh api 'repos/{owner}/{repo}/pulls?state=open&per_page=100' --jq '.[] | select(.user.login|test("renovate")) | [.number,.head.ref,.title] | @tsv'`
2. For each PR, get the check status: `gh pr checks <n>` (or `gh api repos/{owner}/{repo}/commits/<sha>/check-runs`).
3. Green PR: make sure auto-merge (squash) is on. Nothing else.
4. Red PR: start the `ci-watcher` agent to get the failing job and the 30 useful lines. Then:
   - Lockfile or snapshot problem: fix it on the Renovate branch and push.
   - Real breaking change: start the `fixer` agent with the error. One round. If it still fails, report it to the user.
   - Flaky test: fix the test, do not just rerun CI.
5. Report in a short table: PR, status, action taken.

Keep the session small: do not read the source code unless a fix needs it.
