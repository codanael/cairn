# Home for the Editor profile

## Why

Step U7 of the UX plan. The application owner and the infrastructure
engineer (role `product-owner`) want to know, when they open Cairn,
what needs them on their own items: a new exploited CVE, an ended
support, a missing owner or support team, a data error, and what
changed. Home (steps U4 and U5) gives them only the list "My items" and
their stars.

## What changes

- Two new reads, in the reporting module, each one SQL statement run as
  the caller (row level security and tenancy apply), with no path
  parameter (so the leak suite of `tests/test_tenancy_rls.py` calls
  them) and no SECURITY DEFINER function. No migration.
  - `GET /home/attention?limit=10`: on the caller's items (as "My
    items": their person or one of their teams is the owner, the
    business owner, the technical owner or the support team; not
    retired or disposed), the counts (items, with an open vulnerability,
    past end of support, with a data error) and the items that need an
    action, the most critical first, each with its reasons and since
    when:
    - an open CVE of the CISA KEV list (exploited) or of critical
      severity, with no decision in force;
    - the support of its product model or operating system has ended;
    - an application or a business service with no owner, no support
      team or no criticality (only these classes, so the list stays
      short);
    - it breaks a data quality rule (the most severe one is named).
  - `GET /home/changes?limit=10`: the newest versions of the caller's
    items (retired ones too), with who, from where (origin), why, and
    the labels of the fields changed. No value: the history of the item
    has them.
  - `person: false` with sign-in off or for a sign-in that is no person
    of Cairn (then every count is 0), not an error.
- Home of the Editor profile, first on the page: "Needs your action"
  (the tiles "Your items", "With an open vulnerability", "Past end of
  support", "With a data error", then a table of the items with why,
  criticality and since), then "Recent changes to your items" (a table:
  item, change, by, when; each item opens on its history). Then "My
  items", the starred searches and dashboards, as before. "Your items"
  and "Past end of support" open the search with the same items.
- Everything stays in the lazy chunk of Home.

## Not in this change

- "Records to review" (record links, sync review): the data care step
  U15 owns them.
- Changes of relationships and contacts in "Recent changes": only the
  versions of the items themselves.
- A link from the tiles "With an open vulnerability" and "With a data
  error": the Vulnerabilities and Data quality pages have no filter for
  "my items" yet. The table below lists those items.
- "Declare an application" in the header: later.
