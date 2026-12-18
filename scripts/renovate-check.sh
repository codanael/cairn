#!/usr/bin/env bash
# Daily Renovate check in a NEW, small session (not in a long session).
# Run by cron, or copy the command into a GitHub Action.
set -euo pipefail
cd "$(dirname "$0")/.."
claude -p "/renovate-check" \
  --model sonnet \
  --max-budget-usd 3 \
  --output-format json \
  | tee -a .claude/renovate-runs.jsonl \
  | jq -r '"cost: \(.total_cost_usd) USD, turns: \(.num_turns)"'
