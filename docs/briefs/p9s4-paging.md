# p9s4 part 1: pages for the relations and the impact of an item

Goal: the item page never loads or shows a full list. Design: `docs/design/phase9-screen-review.md`, rule 1.1,
sections 3.4 and 3.5 (tab Relations), section 6. The breaking API change is approved (question 5).

API (one SQL statement per call, `docs/data-access.md`):

- `GET /cis/{id}/relationships` returns `items`, `total`, `limit`, `offset` and the counts by relation type and
  direction. New: `type`, `direction`, `class`, `q`, `limit` (default 25, at most 100), `offset`. Stable order.
- `GET /cis/{id}/impact` gains `class`, `limit`, `offset`, and counts by class and by criticality for the whole
  answer. `summary=true` keeps its shape. `hidden` keeps its meaning: never name or count more than today.
- Do not change `cmdb.impacted_by_set` or `cmdb.ha_eval`: step p9s19 works on them now and owns migration 0092.
  Use 0093 if you need a migration.

UI: tab Relations shows groups with their count, 10 rows each, then "Show all N" (25 rows a page, search, class filter).
Change and Remove show only after "Change or remove". The impact tables: counts first, then pages of 25.
Graph: above 50 items show counts first, and draw only when asked. The owners' CSV must still hold every impacted
item, not one page: keep it complete. Find and fix every other caller that relied on full lists.

Not here: the Overview redesign, "All sections", print, SBOM form, flashing tabs (parts 2 and 3).

Checks: API tests (paging, filters, totals, row-level security with hidden items); a test that reads the OpenAPI file and
fails for an item list call without `limit` (with a short, reasoned list of exceptions, `history` until p9s7); a plan
or work check at scale; UI tests; `docs/ui-design.md` gains rule 1.1 (25 rows) and "actions after a click".
Done: `make check` green, OpenAPI file, client and openspec updated.
