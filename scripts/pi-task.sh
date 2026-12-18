#!/usr/bin/env bash
# Send a simple task to pi (local qwen, 128k context) and print a short answer.
# Claude Code calls this through Bash. Pi reads the big inputs, so Claude does not.
#
# Usage:
#   scripts/pi-task.sh "Summarize the errors in this log" < ci.log
#   scripts/pi-task.sh --write "Add docstrings to src/cairn/foo.py"
#
# Set PI_PROVIDER and PI_MODEL to the names in your ~/.pi/agent/models.json.
set -euo pipefail
PROVIDER="${PI_PROVIDER:-qwen4}"
MODEL="${PI_MODEL:-qwen4}"
MAX_LINES="${PI_MAX_LINES:-80}"      # cap what comes back into Claude's context
TIMEOUT="${PI_TIMEOUT:-600}"

# Read-only by default. --write lets pi edit files, never run shell commands.
TOOLS="read,grep,find,ls"
if [ "${1:-}" = "--write" ]; then TOOLS="read,grep,find,ls,edit,write"; shift; fi
[ $# -ge 1 ] || { echo "usage: $0 [--write] \"task\" [< input]" >&2; exit 2; }

# Only one pi call at a time: the machine cannot serve calls in parallel.
LOCK="${PI_LOCK:-/tmp/pi-task.lock}"
exec 9>"$LOCK"
if ! flock -w "${PI_LOCK_WAIT:-600}" 9; then
  echo "pi is busy with another call (waited ${PI_LOCK_WAIT:-600}s). Try again later, or do the task yourself." >&2
  exit 75
fi

PROMPT="$1

Answer in 40 lines or less. Start with the answer. If you are not sure, say so."

# Input is a pipe or a file only: the shell of an agent may give a socket that never ends.
if ! [ -p /dev/stdin ] && ! [ -f /dev/stdin ]; then
  out=$(timeout "$TIMEOUT" pi -p --no-session --provider "$PROVIDER" --model "$MODEL" --tools "$TOOLS" "$PROMPT" 2>&1 </dev/null) || rc=$?
else
  PROMPT="The other text in this message is the input (a log or a file). Do this task on it: $PROMPT"
  out=$(timeout "$TIMEOUT" pi -p --no-session --provider "$PROVIDER" --model "$MODEL" --tools "$TOOLS" "$PROMPT" 2>&1 <&0) || rc=$?
fi
printf '%s\n' "$out" | head -n "$MAX_LINES"
[ "$(printf '%s\n' "$out" | wc -l)" -gt "$MAX_LINES" ] && echo "[pi output cut at $MAX_LINES lines]"
exit "${rc:-0}"
