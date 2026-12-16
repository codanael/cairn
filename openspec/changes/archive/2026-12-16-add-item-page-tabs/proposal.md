# UX plan step U11: the item page as a hub (header, Overview, tabs)

## Why

Idea 9 and section 5.3 of the UX plan. The item page is the most used page.
It showed every section at once, one under the other: a long page where the
key facts and what needs action are hard to find. The owner said yes to
question 1 of the plan: the page opens on a summary with tabs, and keeps the
long page as the tab "All sections", for print, for people who like one
page, and for open mode (sign-in off).

## What changes

- **Header**: the name, the class, organization, criticality and support
  end as before. One primary action, "Edit"; the other actions are in a
  "More" menu (the Menu part): Copy, Save as template, See at a date
  (new here, it opens `/cis/:id/at`), Print, then Delete after a line.
  Restore stays a button on a deleted item. Actions a person may not use
  are not drawn.
- **Action pills** under the header: only what needs action, each a link to
  its place: "1 exploited CVE" (open exposures to a CVE of the CISA list of
  known exploited ones) opens the Security tab at the vulnerabilities, and
  "No owner" (no owner, business owner or technical owner) opens the
  contacts.
- **Tabs** (the Tabs part, as links): Overview, Relations, Security,
  Sources, Activity, All sections. Each section of today is in one tab
  (`ci-tabs.ts`); "All sections" has them all, with the section navigation.
  The Overview has the key facts, the first 6 attributes ("Show … more
  attributes"), the contacts, the first 5 relationships and the last 5
  changes, with links to their tabs. Security shows when the class can hold
  software or the item has an open exposure; Sources always for a writer,
  for a reader when the item has identifiers. Relations and Security show a
  count when it is more than 0.
- **The tab is in the address** (`?tab=relations`): links, reload and the
  back and forward buttons work. An old link to a section (`#contacts`,
  `#history`, `?view=impact`) opens the tab that holds it and scrolls to
  the section.
- **Default tab**: Overview; "All sections" in open mode, so the page of
  open mode is the page of before.
- **Print** uses "All sections": from another tab, Print goes there first.
- The sections are the same parts as before (no copy). The history table,
  the "More" menu, the pills and the short lists of the Overview are their
  own files, loaded with `@defer`, so the first download stays under the
  budget.
- `docs/ui-design.md`: the rule "No tabs that hide sections" becomes "The
  item page opens on a summary. Tabs give the depth. The tab 'All sections'
  shows everything on one page."

## Out of scope

Quick edit in a Drawer, closed inline forms and the "where a value comes
from" link of the Overview (step U12); the impact sentence with numbers and
the list first in Relations (step U13); the "Next steps" list after a new
application; a default tab by the page a link comes from. No API change.
