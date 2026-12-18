#!/usr/bin/env bash
# PreToolUse hook (Bash). Rewrites test commands so only the end of the output
# and the error lines reach the context. Based on the official example in the
# Claude Code docs (tail -n 100). Needs jq.
input=$(cat)
cmd=$(printf '%s' "$input" | jq -r '.tool_input.command // ""')

# Only touch test and check commands, and only once.
# Safety: only a plain test command, with no ; & | ` $ ( ) < > in it.
# A chained command (e.g. "rm x && pytest") is never rewritten or allowed here.
# grep matches line by line, so a command of several lines is refused first.
[[ $cmd == *$'\n'* ]] && exit 0
if printf '%s' "$cmd" | grep -Eq '^(timeout [0-9]+ )?(uv run pytest|pytest|npm (run )?test|npx ng test|make check|npx playwright test)( [^;&|`$()<>]*)?$'; then
  log=/tmp/claude-test-$$.log
  new="( $cmd ) > $log 2>&1; rc=\$?; grep -nE '(FAIL|ERROR|Error:|failed|passed|AssertionError)' $log | tail -n 60; echo '--- last 40 lines ---'; tail -n 40 $log; echo \"full log: $log\"; exit \$rc # trimmed-by-hook"
  # updatedInput replaces the whole input: keep timeout, run_in_background and the rest.
  printf '%s' "$input" | jq --arg c "$new" '{hookSpecificOutput:{hookEventName:"PreToolUse",permissionDecision:"allow",updatedInput:(.tool_input + {command:$c})}}'
  exit 0
fi
exit 0
