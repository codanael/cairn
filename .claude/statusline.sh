#!/usr/bin/env bash
# Status line: model | cost | context % | cache | 7-day limit. Needs jq.
in=$(cat)
model=$(jq -r '.model.display_name // "?"' <<<"$in")
cost=$(jq -r '.cost.total_cost_usd // 0 | . * 100 | round / 100' <<<"$in")
ctx=$(jq -r '.context_window.used_percentage // 0 | round' <<<"$in")
warm=$(jq -r 'if .prompt_cache.warm == true then "warm" elif .prompt_cache.warm == false then "COLD" else "-" end' <<<"$in")
hit=$(jq -r '.prompt_cache.hit_ratio // empty | . * 100 | round' <<<"$in")
week=$(jq -r '.rate_limits.seven_day.used_percentage // empty | round' <<<"$in")
out="$model | \$$cost | ctx ${ctx}%"
[ "$ctx" -ge 50 ] 2>/dev/null && out="$out (finish step, then /clear)"
out="$out | cache $warm${hit:+ ${hit}%}"
[ -n "$week" ] && out="$out | 7d ${week}%"
printf '%s' "$out"
