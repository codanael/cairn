---
name: feature-step
description: Build one roadmap step from start to merged PR - implement, review, fix, push, PR with auto-merge, watch CI, update the roadmap state. Use when the user says "next step" or names a step like p7s10.
---

# Build one roadmap step

1. Read `docs/roadmap-state.md`. Find the step to build (the one the user named, or the first open step). Read only the design section for this step (`docs/design/<phase>.md`), not the whole file.
2. Write a short brief (20 lines max) in `docs/briefs/<step>.md`: goal, files to touch, checks to add, done criteria. Commit it.
3. Start the `implementer` agent with: the step id, the path of the brief, the base branch. It works in its own worktree and commits. It does not push.
   - Note: `isolation: worktree` starts from the default branch. If the step depends on an unmerged branch, tell the agent to run `git merge <base>` first.
4. Choose the review size:
   - Small step (less than ~200 changed lines, no schema or security change): review the diff yourself with `git diff --stat` and a targeted read. Skip the reviewer.
   - Other steps: start the `reviewer` agent with the branch name. It returns findings.
5. If there are BLOCKER or MAJOR findings, start the `fixer` agent with the findings list. One fix round only. If findings remain, stop and ask the user.
6. Push the branch. Open the PR with `gh`. Turn on auto-merge (squash).
7. Run `scripts/watch-pr.sh <n>` as a background command. It costs no tokens while it waits, and you are told when CI ends or the PR merges. While CI runs, you may prepare the brief of the next step (step 2 only, not the build).
   - If it prints `CI FAILED`: start the `ci-watcher` agent to read the failing job, then the `fixer` agent. Push, and start the watch again.
   - If the PR gets review comments, type `/steward` instead: it is the built-in watch that answers comments and fixes checks.
8. When CI is green and the PR is merged: delete the branch, mark the step done in `docs/roadmap-state.md`, commit and push it.
9. Report to the user in 5 lines max: PR link, what changed, what was checked, cost of the step (`/usage`).

Rules:

- Push every step. Never keep finished work only in a local worktree.
- Never paste full test logs into the context. Use the trimmed output.
- If the context is above 50 %, finish the current step, then tell the user to run `/clear` before the next step.
