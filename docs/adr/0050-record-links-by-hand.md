# ADR 0050: Links from a record to an item, by hand

- Status: proposed
- Date: 2026-12-11

## Context

Roadmap item 8.2, the second step of phase 8 (design
`docs/design/application-sources-and-api-map.md`, sections 3.3 to 3.6, 4.1
and 7). A Git repository, a Sonar project or a package do not fail at run
time: they stay raw records of their source (`recon.source_record`, ADR
0028), linked to an item, usually a component (ADR 0049). Phase 4 gives a
record one sticky item (`source_record.ci_id`); a repository that builds
several components needs several items. This step adds the links, the
refused links, the "Sources" view of an item, the "Link a source" dialog
and the page "Records to link". Automatic chains (4.2), suggestions (4.3,
roadmap 8.9) and connectors come later. No new dependency, extension or
SECURITY DEFINER function.

## Decision

### Tables (migration 0054, schema `recon`)

- `recon.record_link (record_id, ci_id)`, the primary key of the design,
  with a role, a method (`manual`; `suggestion`, `rule` and `chain` are
  allowed for later steps), the evidence, who linked and when.
- The roles are data: the lookup list `record_link_role` (Source code,
  Code quality, Package, Security scan, Run time). An administrator may
  add values.
- `recon.link_refusal (record_id, ci_id)`: a link a person said is wrong.
  No suggestion exists yet; a person writes a refusal when they unlink a
  link as wrong ("This link is wrong: never suggest it again"). A link made
  again by hand removes the refusal: the person changed their mind.
- `recon.record_link_history`: every version of a link and of a refusal,
  with the change set and the owner organization of the item, as for
  identifiers.

### The link carries the identity of its record

The source, the type and the key of the record are copied on the link
(they never change; a foreign key on the three columns keeps the copy
right). So a caller who reads the item, but not the records of its
source, still sees *which* record is linked.

### Rights and tenancy (design 3.3, 3.5, 9.1)

- To link, unlink or refuse, the caller needs the right to change the item
  (class right `update`, write access to its organization), checked by
  triggers, as for identifiers. To link a record, the caller must also
  read it. A link someone else made to a record the caller may not read
  can still get another role, be unlinked or be marked wrong by the
  caller: they see the link, so the refusal copies the record from it.
- **No row policy of phase 4 changes.** A record stays readable only by
  those who may write the organization of its source (administrators and
  people with a grant on it, design 9.1). We did not widen the policy of
  `source_record` to "linked to an item I read": the review queue, the
  run pages and the explain panel read that table, and each of them would
  then show records of other units.
- A link and a refusal are visible when their item is. The record behind
  the link (when it was last seen, whether it is gone, its summary and
  address in the tool) is shown only to those who read the records of its
  source; the summary only to those who may read the payload (migration
  0036). So a unit that reads a shared component sees "Git
  `it/checkout-core`, Source code, linked by ana", but not the data of the
  IT source. The numbers every unit needs (quality gate, archived) reach it
  as attribute claims of later connectors (design 3.6).
- A product owner with no grant on the organization of a source cannot
  see its unlinked records, so cannot link them by hand. They will see
  them as suggestions for their own items (8.9), as the owner decided.
- A search lists only links to items the caller reads: it never names a
  hidden item. A record linked only to a hidden item looks unlinked to
  that caller.

### Reading the design

These points of the design were open to reading; this is the reading
chosen:

1. **"Sources" tab.** The item page has sections, not tabs, and already
   has a section "Sources" (where the values come from, ADR 0030). The new
   section is called **"Linked records"**, grouped by source (one heading
   per tool). It is shown for applications, components, application
   instances and OpenShift workloads.
2. **On an application, read only.** The section shows the links of the
   application itself, of the live items it contains (its components and
   instances) and of the live items that are an instance of one of its
   components, each with the item it is on. It offers no "Link a source"
   there: links go on the components and instances.
3. **"Shown in the history of the item".** The `cmdb` module must not read
   the `recon` schema (recon depends on cmdb, not the reverse, ADR 0003).
   The last 50 changes of the links of an item are shown at the end of
   the "Linked records" section ("Changes of the links"), not in the
   History list of the page.
4. **Linked records only.** The section lists `record_link` rows. The
   records the reconciliation matched to the item (`source_record.ci_id`)
   stay in the "Sources" section.
5. **Records to link.** The records of the sources the caller reads that
   have no sticky item of phase 4, no link the caller sees, and are not
   ignored. Records of people, teams and software lists are left out.
   "Ignore this record" is the decision `ignore` of the review queue
   (ADR 0029): only administrators and importers make it. Without
   suggestions (8.9) there is no "best suggestion" column yet.
6. **Gone.** A record is gone when the missing step marked it gone, when
   it was missing in as many full runs as the grace of its source, or when
   it was not seen for longer than the source's `stale_after_hours`. The
   link stays, and the section says "No longer sent, last seen ...".
7. **The role.** One role per link, required. The form guesses it from the
   record type (a repository gives "Source code"); the person may change
   it.
8. **Chain links.** No chain exists yet. The function that unlinks already
   refuses to remove a `chain` link alone unless it is marked wrong.
9. **Open in the tool.** The address is the `web_url`, `html_url` or `url`
   of the payload, http or https only, opened with `noopener`.

### API

- `GET /cis/{ci_id}/record-links`: the links (with the record when it may
  be read), the refusals, the last changes, the roles, and whether the
  caller may change them.
- `POST /cis/{ci_id}/record-links` (`record_ids`, `role`),
  `DELETE /cis/{ci_id}/record-links/{record_id}?wrong=`,
  `DELETE /cis/{ci_id}/record-refusals/{record_id}`: each one statement,
  answering with the links of the item.
- `GET /source-records?source=&q=&filter=all|to_link|ignored`: the search
  of the dialog and the page "Records to link". Each record says the items
  it is linked to, so a record linked elsewhere is marked, not hidden.

## Consequences

- 8.4 (the Git connector) sends one record per build folder; people link
  them here. 8.5 to 8.9 add links with the methods `chain`, `rule` and
  `suggestion`, and read the refusals.
- A search over the records of one source is a scan of that source's
  records (500 to 3,000 for a Git source, design 3.5): 5,000 records
  answer in well under a second (`tests/test_record_links.py`).
- Links, refusals and their history are lost if the migration is undone.
