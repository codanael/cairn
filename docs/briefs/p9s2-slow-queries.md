# p9s2 part 2: make the slow screens fast at 50,000 items

Goal: p95 under 1 s at 50,000 items, with row-level security on, same answers as today.

Screens, in order (admin / product owner, before):

1. CVE list 2.8 s / 0.13 s (first: main use of Cairn).
2. Report "single points of failure" 233 s / 252 s (`cmdb.ha_eval` joins badly; then the walk per host).
3. Impact of a datacenter 7.5 s / 2.2 s, and its graph 1.9 s / 1.8 s.
4. Software list 1.5 s / 0.36 s.
5. If time is left: home to-do list, "most exposed" of a CVE page.

Rules: fix the cause in SQL (query form, index, fewer rows) in migration 0090. No new table to keep in
step, no materialized view, no API change, no dropped column, no cache. Measure the price of any index.
Each fix has a plan or work test (pages or rows, no wall clock) that fails on the old query.
Commit after each screen. Do not touch `src/cairn/demo*`, `scripts/slow_queries_report.py`,
`docs/sizing.md`, `tests/test_scale_seed.py`.
