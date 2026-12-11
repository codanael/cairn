# ADR 0043: Ranking vulnerabilities by business impact under tenancy

- Status: proposed
- Date: 2026-12-10

## Context

Phase 5, step 5 (roadmap 5.3, part 2). Cairn knows which items have which
vulnerability (ADR 0042). The driving use case of Cairn is: when a new CVE
drops, rank what it touches by business impact. "Business impact" needs
the impact graph: a server with Log4Shell matters because of the services
its failure takes down. But a unit must not learn about another unit
(ADR 0017), and only the reviewed walks (`*_full`) may cross organizations
for a request. No new SECURITY DEFINER function, extension or dependency.

## Decision

- **A fixed order, not a score** (owner question 2): known exploited (CISA
  KEV) first, then the highest business criticality reached, then the EPSS
  score, then the CVSS score, then the number of exposed items, then the
  code. Each row of the list has the values that give its place, and the
  page says it in words ("Known exploited. Reaches a critical business
  service. 12 items."). No invented number.
- **The reach is computed by the worker on the full graph.**
  `vuln.ci_reach` has, for each item with an open exposure and each
  organization its failure impacts, the highest criticality among the
  impacted items of that organization (the item itself counts), the
  highest criticality among its business services and how many there are.
  The worker runs the walk of migration 0004 (`cmdb.impacted_by_set`, 50
  steps) as the owner, item by item, in batches of 200 (one transaction
  each): after each match for the items that have no row yet (or moved),
  and every night for all (job `vuln.reach`), because relationships and
  criticality change. This is the trusted evaluation of the full graph of
  ADR 0018, and it needs no definer function.
- **The reach is masked by a policy.** A scoped caller reads a row of
  `ci_reach` only when it reads both the organization of the exposed item
  and the organization of the row. So a unit's rank only counts what the
  unit may read (its own items and the shared ones): the same masked value
  as the item page. A caller who reads every organization gets the true
  rank. The item itself always counts, read live from `cmdb.ci` as the
  caller, so a new exposure ranks by its own criticality before the worker
  computes its reach.
- **The CVE page is live.** `GET /vulnerabilities/detail` calls the
  reviewed walk `cmdb.impacted_by_set_full` once from the exposed items the
  caller reads, and joins the result to `cmdb.ci` as the caller: the
  business services at risk are named only when the caller reads them; the
  others are a count (`hidden`). Its reach is exact, as on the impact page.
- **A unit sees its organizations; an overseer chooses** (the recommended
  answer of the design). The list, the CVE page and the exposed items take
  `organization` (with its sub-organizations by default), a plain filter
  on top of the policies; an organization the caller does not read gives
  an empty answer, as an unknown one. Owner question 7 keeps its answer: a
  unit is not told that an item of another organization under its service
  is exposed.
- **The id of a vulnerability is a query parameter**
  (`/vulnerabilities/detail?id=CVE-2021-44228`), so the leak suite of
  `tests/test_tenancy_rls.py` covers the new GET operations as they are. An
  alias (`GHSA-...`) names the same vulnerability.
- **An item that comes back is matched at the next run.** The matcher also
  takes the items with a software list whose row in `cmdb.ci` changed
  (`updated_at`) since 15 minutes before its last run (`vuln.match_mark`).
  So a retired or deleted item that becomes active again gets its
  exposures at the next run (the hourly sweep at the latest), not at the
  weekly full run. No trigger on `cmdb` tables and no new index: the
  matcher reads `list_ci` and each item by its primary key. The margin
  covers a transaction that was still open when the last run started; a
  longer one is caught by the weekly full run.
- The owner of an exposed item is read through a view the party module
  publishes, `party.ci_contact_info` (with the rights of the caller).

## Consequences

- On the generated data of step 4 (2,000 hosts, about 200,000 open
  exposures of 20,000 vulnerabilities, 500 instances and 100 business
  services on top), on PostgreSQL 16: the reach of the 2,000 exposed items
  takes about 3 seconds, the ranked list about 0.3 second as the owner and
  as a scoped caller, the CVE page and its exposed items about 30
  milliseconds (`tests/test_vuln_page_scale.py`). If exposures grow to
  millions, a summary table per vulnerability and organization written by
  the matcher can replace the aggregate without a change of the API.
- The reach in the list can be up to a day old for relationships and
  criticality changed since; the page shows when it was computed. The CVE
  page is always live.
- A unit may see a lower rank than an administrator for the same CVE. This
  is on purpose: the rank only uses what the unit may read.
- Undo: see the header of migration 0047.
