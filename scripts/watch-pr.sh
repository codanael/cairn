#!/usr/bin/env bash
# Watch one PR until CI ends and the PR is merged or closed. Prints one line per change.
# Costs no Claude tokens while it waits. Claude runs it as a BACKGROUND command
# (or through the Monitor tool) and is told when it prints or ends.
#
# Usage: scripts/watch-pr.sh <pr-number> [interval-seconds]
set -uo pipefail
PR="$1"; EVERY="${2:-60}"; last=""
while true; do
  st=$(gh pr view "$PR" --json state,mergeStateStatus,statusCheckRollup \
    --jq '[.state, .mergeStateStatus,
           ([.statusCheckRollup[] | [.conclusion, .status, .state] | map(select(. != null and . != ""))[0]] | group_by(.) | map("\(.[0])=\(length)") | join(","))] | join(" | ")' 2>/dev/null) || st="cannot read the PR (try: gh pr view $PR)"
  if [ "$st" != "$last" ]; then echo "$(date +%H:%M) PR #$PR: $st"; last="$st"; fi
  case "$st" in
    MERGED*)  echo "DONE: PR #$PR merged. Delete the branch and update docs/roadmap-state.md."; exit 0 ;;
    CLOSED*)  echo "DONE: PR #$PR closed without merge."; exit 1 ;;
    *FAILURE*|*TIMED_OUT*|*CANCELLED*|*ACTION_REQUIRED*)
      echo "CI FAILED on PR #$PR. Get the failing job with: gh run view --log-failed | tail -n 80"; exit 2 ;;
  esac
  sleep "$EVERY"
done
