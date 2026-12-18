# Phase 7, step 14: monitoring and hardening

## Why

Operators must know which metrics Cairn emits, which alerts to set, and how to cut the network to what Cairn needs.

## What changes

- `docs/monitoring.md` and a link in `deploy/README.md`.
- A NetworkPolicy template in the chart, off by default, with values and render-time checks.
- `tests/test_monitoring_doc.py`: the guide matches the code, and the chart text is checked.
- No new metric: no alert needed one.

## Out of scope

Dashboards, a `/metrics` page, rule files for one tool, new dependencies.
