# p9s19: a faster walk of the links

Goal at 50,000 items, with row-level security on: single points of failure (6 to 8 s today), datacenter impact (2.1 s),
datacenter graph (1.1 s) under 1 s each; `impact?summary=true` and `/criticality` of the datacenter (1.4 s) under 300 ms.
If a goal cannot be met without a stored table, stop at the best result and say why, with numbers.

Read: `docs/data-access.md`, `docs/sizing.md` lines 250 to 295, migrations 0090, 0055 (latest `impacted_by_set`), 0005.

Ideas already measured or listed: fence the two branches of the walk (about 0.4 s of 1.3 s); one walk with many starts
in place of one walk per host (63 today); build paths only for the rows shown; counts need no paths and no names;
`ha_eval` (1.6 s each call).

Rules: migration 0092, full definitions. Same answers, same signatures, same rights (SECURITY DEFINER, fixed search_path,
grants). No API change, no new table, no cache, no materialized view. Try each function 8 times on one connection: the
generic plan starts at call 6. Do not edit `src/cairn/cmdb/api.py`, `ui/` or the impact and relationships queries of
`store.py`: p9s4 works there. If a gain needs a change there, report it.

Checks: compare old and new answers on the scale seed and on many small random graphs (cycles, redundant providers, optional
links, depth limits, hidden organizations). Work tests (pages or rows, no wall clock) that fail on the old version.
Update `docs/sizing.md` with before and after.
Done: `make check` green.
