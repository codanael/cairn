# UX plan step U13: impact, list first

## Why

Section 5.4 of the UX plan. The impact section of the item page shows a
graph first. The graph is good for 20 items and poor for 200; the list
always works. The views are named in the words of the graph ("Impact",
"Depends on"), not in the words of the person. And for the mail before a
maintenance, a person has to open each impacted item to find its owner.

## What changes

- On the tab Relations, the impact opens on two questions as a switch:
  "What breaks if this stops?" (`?view=impact`) and "What does this need?"
  (`?view=dependencies`). Without a view, the impact shows. Old links
  (`?view=impact`, `?view=dependencies`, `#impact`) keep working.
- The answer is a list by class, the business services (and their
  subclasses) first, then the class with the nearest item. Each table has
  the name, criticality, owner, depth, effect (impact only) and the items in
  between. A sentence gives the numbers: "If this item stops: 2 business
  services, 5 items in all", and the hidden items of other organizations.
- The graph shows only after "Show the graph"; "Hide the graph" hides it.
- "Export the owners of the impacted items" downloads a CSV file: one line
  for each owner of each listed item, by owner; an item with no owner has
  one line with an empty owner.
- The Overview says the impact in one sentence with the same numbers and
  links to the tab Relations, part Impact ("See the impact").
- API: each item of `GET /cis/{id}/impact` and `GET /cis/{id}/dependencies`
  gets its `criticality` and its `owners` (people and teams with the role
  `owner`, by name), read as the caller through `party.ci_contact_info`. An
  item of another organization stays only counted: no name, no owner. An
  owner the caller may not read is left out. No migration.
- The new parts load on first use (`ci-impact.ts`, `ci-impact-line.ts` in
  the deferred Overview, `impact-groups.ts`). The first download grows by
  0.24 kB (499.21 kB to 499.45 kB, budget 500 kB).

## Out of scope

The folded "Advanced" options of section 5.4 (number of steps, relationship
types to follow, optional consumers). The email address of the owners in
the file (the published view of the party module has no email; adding it
needs a migration and a review of personal data).
