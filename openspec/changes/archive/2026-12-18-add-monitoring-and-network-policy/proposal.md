# Phase 7, step 14: monitoring and hardening

## Why

Operators must know which metrics Cairn emits, which alerts to set, and how to cut the network to what Cairn needs.

## What changes

- `docs/monitoring.md` and a link in `deploy/README.md`.
- A NetworkPolicy template in the chart, off by default, with values and render-time checks.
- `tests/test_monitoring_doc.py`: the guide matches the code, and the chart text is checked.
- One new metric, `cairn.sync.runs` (ended sync runs by source and state): no other metric shows a sync that the database refuses.

## Out of scope

Dashboards, a `/metrics` page, rule files for one tool, new dependencies.
