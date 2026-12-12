# UI overhaul, step 7, part A: the Security and Sources pages

## Why

Step 7 of 9 of the UI overhaul
([ADR 0061](../../../docs/adr/0061-ui-overhaul-design-system-adopted.md)).
The Security pages (Vulnerabilities, Patches, Feeds) and the Sources pages
still had the old look. The page of a vulnerability is the page of the main
use case of Cairn: when a new CVE comes, a person must see on one screen if
we are affected, where, how badly and who owns the items, and print it.

Part B (another change) moves the Reports pages.

## What changes

These pages use the shared parts of `ui/src/app/ui/`: page header with the
`h1` and the purpose of the page, tables of the design system (a table that
can be wider than the page is in a named scroll region), table toolbar and
pages, messages, loading, sections, facts and fields.

- Vulnerabilities: the filters, the count, the ranked table, the pages and
  the open exposures over time.
- The page of a vulnerability uses the detail layout. Above it: a pill
  "N items affected", the severity, "Known exploited", and the sentence
  that says why it ranks where it does. The side column holds the facts
  (severity, CVSS vector, known exploited, EPSS, published, other ids) and
  the owners of the exposed items. The main column: the business services
  at risk, ranked, with the criticality meter. Below the two columns, at
  the full width of the page: the exposed items with their owner;
  patches; decisions; what the feeds say; references. A
  "Print" button prints the page with the line "Printed from Cairn on …"
  and without the controls (buttons, check boxes, the choice of the items
  shown, the back link).
- Patches (list and page of one advisory), Feeds, Sources (list, page,
  form, mapping and owner rules), Identification rules, Which source wins,
  Sync runs (list and page of one run), Records to review, Records to link.
- The two imports ("Import from a CSV file", "Import a CSV file with a
  column mapping") show their steps as a numbered line (new shared part
  `ui/steps.ts`). The buttons keep their words: "Check the file", "Send the
  file", "Import N rows".
- Pills only for states that need action: a failed sync run ("Failed"), a
  run stopped by the safety stop ("Safety stop"), a feed in error ("Import
  failed", "Data out of date") and a CVE match ("N items affected").
- On paper, the cells of a data table wrap between words, so a wide table
  fits the page (`ui/table.ts`, print only).
- Labels, names of tables, forms and buttons, ids and texts that people and
  tests use stay the same.
- First download ("Initial total" of `npm run build`): 466.31 kB before,
  466.37 kB after (these pages load on first use; the print rule of
  `ui/table.ts` is in the first download).

No back end, no migration, no API change.

## Not as planned

- The services at risk have no owner in the API (the API gives the owner
  of each exposed item only). The page shows the owners of the exposed
  items, in the side column and in the table of exposed items, and does
  not add an API field.
- On the page of a vulnerability, the exposed items and the sections after
  them are below the two columns, not in the main column: the table of
  exposed items has eight columns and did not fit in the main column at
  1280 px (it scrolled sideways, so the owner, the versions and the reach
  were out of view).
- `licences.ts` has no screen (it holds the words of licences for the
  Software pages): nothing to move.
- The page of a vulnerability has no section navigation: its sections fit
  in a few screens, and the names of its sections would also match links
  that tests look for.
- The table of feeds is in a scroll region named "Vulnerability data from
  the mirror", not "Feeds": the filter "Feed" of the imports must stay the
  only control whose name has this word.

## Out of scope

Reports pages (part B), dialogs (step 8), the decision form and history of
a vulnerability, shared with the item page (`vuln-decisions.ts`).
