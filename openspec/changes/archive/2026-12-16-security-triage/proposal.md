# UX plan step U14: security triage

## Why

Section 5.5 of the UX plan. The Vulnerabilities page has seven filters in
one row, with the same weight: the four questions a security person asks
every day ("is it exploited", "does it reach a critical service", "did
someone decide", "is it new") are lost among rare ones. An editor sees every
item of their organization, not their own. The date of the feeds is only at
the bottom of the list, and the Feeds page sits in the daily Security
navigation. The page of a CVE does not follow the order of the question: are
we hit, where, what to do.

## What changes

- `GET /vulnerabilities` gets the filters of the triage list (migration
  0074, one statement, as the caller): `service` (reaches a business service
  of at least this criticality), `undecided` (only exposures with no
  decision in force), `opened_since` (only exposures found on or after this
  UTC day), `mine` (only the caller's items, as "My items" of Home), the EPSS
  range `epss_min` and `epss_max`, and `feed` (only those this feed names).
  Each has a default, so the calls of before still work.
- The Vulnerabilities page: four quick filters as plain toggles ("Known
  exploited", "Reaches a critical service", "No decision yet", "New this
  week"); the others (organization, severity, reach, EPSS range, feed, the
  kind of match and the decisions) behind "More filters", open when it holds
  a choice. Every filter is in the address; "Clear the filters" drops them.
  A choice "Items: All the items you may read / My items": an editor opens on
  "My items", Security on every item (bare address).
- The line of the feeds (`feed-line.ts`, from Home of U6) is in the page
  header of the Vulnerabilities page, of the CVE page and of the Patches
  page; it turns into a warning banner when a feed is late or in error.
  "Feeds" is in the group Sources of the full navigation (it was in Security;
  it already was in Administration, Sources); its address is the same.
- The CVE page: the header has "Print" and "More" ("Export the exposed
  items", "Export the owners": CSV files of every exposed item). Then: why
  and the business services at risk, the exposed items with owner and
  decision, the decisions, "What to do" (the fixed versions of each package,
  then the patches). Then folded: "What the feeds say", "References". Paper
  shows the folded parts open.
- The decision API already takes a list of items: a writer ticks several of
  their exposed items on the CVE page and records one decision for all (as
  before; now covered by an end-to-end test).
- In the navigation of the Security profile, Software is in the group
  Security (after Patches). "Below version" has a worked example as its
  placeholder.

## Out of scope

- "Open exposures over time" for one CVE: the counts per day
  (`vuln.exposure_daily`) are per organization, severity and KEV, not per
  vulnerability. It needs a new query; a later step.
- A filter by package on the Vulnerabilities page: "More filters" links to
  the Software page, which answers "who has this package below a version".
