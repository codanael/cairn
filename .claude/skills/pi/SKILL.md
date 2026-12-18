---
name: pi
description: Send a simple, low-risk task to the local qwen model through pi, to save Claude tokens. Use for reading big logs or files, summaries, simple searches, docstrings, test data, commit or PR text. Not for design, security, SQL or tricky bugs.
---

# Delegate a simple task to pi (local qwen)

Pi runs a local qwen model (128k context, between Haiku and Sonnet). It costs no Claude tokens.
The gain comes from pi reading the big input. Claude only reads pi's short answer.

## Good tasks for pi

- Read a long CI log or test output and list the real errors (pipe the log in).
- Summarize a big file or a folder ("what does src/cairn/importer do?").
- Find where something is used, when Grep alone gives too many hits.
- Write docstrings, comments, test fixtures, sample data, a changelog, a PR description draft.
- Small mechanical edits in ONE file, with `--write`.

## Never give pi

- Design choices, security, auth, SQL migrations, data access rules, anything in CONSTITUTION.md.
- A task where a wrong answer is hard to see.
- Secrets or `.env` files.

## One pi call at a time

The machine can serve only ONE pi call at a time.

- Never run two pi calls in parallel: no two background calls, no pi call from two subagents at once.
- Wait for one call to finish before you start the next one.
- `scripts/pi-task.sh` also holds a lock: a second call waits until the first one ends (up to 10 minutes), then gives up.

## How

1. Run `scripts/pi-task.sh "<clear task, with file paths>"`. Pipe input with `<` when you have a log.
2. With `--write`, run it only inside a worktree. Then read `git diff` yourself. You own the result.
3. Check pi's answer on one point before you use it (open the file or line it names).
4. If pi fails twice on the same task, do the task yourself. Do not retry more.
