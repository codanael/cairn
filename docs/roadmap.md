# Roadmap: feature parity with iTop

- Date: 2026-12-08
- Status: proposed
- Input: the iTop gap analysis in `docs/research/itop-feature-comparison.md`
  (PR #38). It lists 131 iTop features: 25 Have, 17 Partial, 68 Missing,
  21 Out of scope.

This page orders the Missing and Partial features into phases. Each
numbered item is one pull request with its back end (migration, API,
OpenAPI), its screens, integration tests and end-to-end UI tests. Items in
brackets are the rows of the gap analysis that the item covers.

The order follows Cairn's goal in [vision.md](vision.md): answer "which
business services are at risk from this CVE, and who owns them?" Parity is the
target, but the vision decides the order.

## Scope

- **In scope:** every Missing and Partial row, except the rows listed under
  "Not planned" below.
- **Out of scope:** the ITSM rows (tickets, service desk, changes, SLAs,
  portal). [vision.md](vision.md) says Cairn links to tickets and does not
  replace the ticketing tool. We keep this.

### Not planned

| Row | Why |
|---|---|
| Multi-language data (translated values) | One estate, one working language. Paid in iTop. |
| Kanban, Gantt and calendar views | Views for tickets and projects, which are out of scope. |
| AI / LLM connection base | Not in the vision, and it risks a call to a cloud service. |
| Full query language (OQL) as text | Replaced by structured filters (item 6.1), which cover the same questions with less risk. |
| Password, file and image attribute types | Secrets do not belong in the CMDB. Files come as attachments (item 7.1). |
| Actions on a state change (state machine actions) | Covered by triggers and webhooks (item 7.2). |
| Chat connectors for Slack, Teams, Google Chat | Cloud services. A generic webhook (item 7.2) reaches an on-prem chat. |
| DNS and DHCP management | Cairn records IP addresses and subnets (item 3.5); it does not run network services. |

## Phases

### Phase 0: enablers

No gap row, but later phases need them.

- 0.1 A large seed (about 5,000 CIs) to check query plans, as
  [data-access.md](data-access.md) asks.
- 0.2 A `jobs` module: a job queue in PostgreSQL, a worker process and
  schedules stored as data [Scheduled background jobs].

### Phase 1: sign-in and roles

- 1.1 The API checks bearer tokens from Keycloak, maps roles, offers
  `GET /me`, and stores the origin of each change (UI, CSV, sync, API)
  [Single sign-on; LDAP / AD sign-in through Keycloak; API users with tokens;
  Check credentials; Origin of a change].
- 1.2 The UI signs in with the code flow and PKCE. It replaces the typed name.
- 1.3 Rights per role, class and action, checked in the database
  [Profiles; Read-only console access].
- 1.4 A log of write calls to the API [Log of API calls].

### Phase 2: owners and impact on screen

- 2.1 A `party` module with organizations as a tree, and a tree view
  [Organizations; Hierarchical keys].
- 2.2 People and teams, with a manager [People and teams].
- 2.3 Contacts with a role on a CI (owner, support team), and a business
  criticality attribute [Contacts with a role; Business criticality]. Done
  in migration 0017 ([ADR 0018](adr/0018-contacts-and-business-criticality.md)):
  roles as data, contacts with history, "Owned items" on person and team
  pages, criticality as a column with an effective criticality from the
  impact walk.
- 2.4 Rights limited to organizations: a product owner changes only the
  applications they own, inside the organizations their grants cover
  (built on 2.8) [Rights limited to some organizations].
- 2.5 Dependency analysis and a graph view of impact and dependencies, with a
  print layout [Dependency analysis; Graphical impact view; Print a CI page].
  Done in migration 0021 ([ADR 0022](adr/0022-graph-of-impact-and-dependencies.md)):
  dependencies as the reverse of impact, a bounded graph API, Impact and
  Depends on views with a list and an SVG graph, and a print style sheet.
- 2.6 Site, building and room classes [Locations].

#### Tenancy

The owner wants Cairn to serve an IT department that runs the
infrastructure and applications of several business units. Each unit sees
and changes only its own items, plus the IT department's shared
infrastructure (read only), enforced in PostgreSQL. People who oversee
several organizations see all of them. The plan is in
[ADR 0017](adr/0017-tenancy-every-ci-belongs-to-one-organization.md). These
items come after 2.2 and before 2.4.

- 2.7 An owner organization on every CI: `org_id`, a default organization
  for clients that do not send one, a `shared_read` flag on organizations,
  the organization on the CI screens, list filter and CSV import. Data only:
  nothing is hidden yet.
- 2.8 Write scope with grants: a person or a team gets `read`, `write` or
  `overseer` on an organization and its subtree. An overseer is not a
  Keycloak role: it is a grant on several organizations or on a parent
  organization, named so the UI can show "Overseer of: A, B, C". Provider
  staff (admin, or a grant on the root) have every organization. Triggers
  refuse writes outside the caller's write scope. Done in migration 0015:
  grants of people, teams and machine clients, an "Access by organization"
  page, and a check that an administrator turns on once the grants are
  given.
- 2.9 Read isolation with row level security, failing closed: callers see
  only the CIs of their read scope and of `shared_read` organizations, and
  no scope means no rows. Matching CIs by name becomes per organization.
  Impact still walks the full graph, but masks the CIs the caller may not
  see. Done in migration 0016: a database role `cairn_scoped` that the
  request switches to, policies on CIs, relationships, history, parties and
  grants, and a second switch ("Reading by organization") that an
  administrator turns on after the check of writes.

### Phase 3: a richer model

- 3.1 An API and screens to change the metamodel; new types URL, email,
  phone, duration and Markdown text [Change the data model without code;
  Typed attributes]. Done in migration 0019: admin-only functions to add and
  change classes, attributes, relationship types and rules, a history of
  changes with a version number, and a "Data model" page
  ([ADR 0020](adr/0020-metamodel-changes-through-the-api.md)).
- 3.2 Lookup lists, product models (brand, model) and end-of-life dates
  [Lookup lists; Brand and model; End-of-life dates]. Done in migration
  0020: lists of values that administrators edit and a `lookup` attribute
  type, manufacturers and product models with their dates, a product model
  and an operating system on each item, the end-of-support status of items
  with a filter and a report, and "Lists" and "Product models" pages
  ([ADR 0021](adr/0021-lookup-lists-and-product-models.md)).
- 3.3 Identifiers (`ci_identifier`), uniqueness rules and a duplicates report
  [Uniqueness rules; Duplicate detection]. Done in migration 0022:
  identifiers of an item with a normalized value per kind, in the item form
  and the CSV import; uniqueness rules per class and scope that the database
  enforces with a key table; a report of possible duplicates (shared
  identifiers, alike names), and "Uniqueness rules" and "Possible
  duplicates" pages
  ([ADR 0024](adr/0024-identifiers-and-uniqueness-rules.md)).
- 3.4 Attributes on relationships, such as protocol and port
  [Links with attributes; Data flows; Cable management]. Done in migration
  0023: typed attributes per relationship type that administrators edit,
  values checked by the database with the rights, tenancy and history of the
  relationship, the types `data_flow` and `cabled_to`, attribute columns in
  the CSV import, and the attributes on the item page, in the graph and on
  the "Data model" page
  ([ADR 0025](adr/0025-attributes-on-relationships.md)).
- 3.5 Class packs, one small PR each: containers and images; database
  schemas; network devices, subnets and IP addresses; storage; racks and
  power; end-user devices; CI groups [Containers; Database schemas; Network
  devices; IP address management (inventory only); Storage; Racks;
  End-user devices; CI groups].
  Containers and images: migration 0024
  ([ADR 0026](adr/0026-class-packs.md)): container platforms, namespaces and
  images with a digest, and the type `uses_image`. Database schemas:
  migration 0025, a schema runs on an instance and applications depend on
  it. Network: migration 0026, network devices, subnets and IP addresses,
  an address kept inside its subnet, and the addresses on the page of a
  subnet. Storage: migration 0027, arrays, NAS, volumes and shares, and
  hosts that mount them. Racks and power: migration 0028, racks and
  enclosures as places, positions in units on `located_in`, PDUs and power
  sources, and the units on the page of a rack. End-user devices:
  migration 0029, PCs, phones, tablets and peripherals, with their user as a
  contact. CI groups: migration 0030, groups of any CIs with the type
  `in_group`, and the members on the page of a group.
- 3.6 Allowed lifecycle transitions, retired items hidden by default, and a
  view of deleted items with restore [State machine; Obsolescence flag;
  Archive mode]. Done in migration 0031: allowed changes of lifecycle per
  class, inherited down the class tree and checked by the database, retired
  and disposed items left out of lists, search, pickers and reports unless
  asked for, a "Deleted items" page, and a restore that checks the rights,
  the uniqueness rules and the relationship rules again
  ([ADR 0027](adr/0027-lifecycle-transitions-retired-and-deleted-items.md)).

### Phase 4: reconciliation from several sources

- 4.1 Sources, raw records (`source_record`), runs and identification rules
  [Data synchronization engine; Choose the matching keys; Import of linked
  objects by an attribute]. Tenancy: each source has a default owner
  organization, and rules may set the owner from a record field; a sync
  never moves a CI to another organization without a rule.
  Part 1 done in migration 0032: sources (administrators only, with
  history), runs and the latest state of each raw record, the push API
  (open a run, send batches, complete with counts; wrong counts fail the
  run) and a "Sources" page. Runs and records are read only by those who
  may write the source's organization
  ([ADR 0028](adr/0028-reconciliation-sources-runs-and-the-identity-of-a-run.md)).
  Part 2 done in migration 0033: mapping per source and record type, owner
  rules, identification rules by class (seeded), the job `recon.run` that
  maps, matches and plans a run as its source and stops at `planned`, the
  review queue, and the pages "Mapping", "Identification rules" and
  "Records to review"
  ([ADR 0029](adr/0029-reconciliation-mapping-identification-and-the-plan.md)).
  Part 3 done in migration 0035: the apply step, in batches, as the source,
  with approve and cancel
  ([ADR 0031](adr/0031-reconciliation-the-apply-step.md)).
- 4.2 Each source's claims (`ci_attr_claim`), "which source wins" rules
  (`recon_rule`), manual edits as a lock, and a panel that explains where a
  value comes from [Per-field policy; Explain where a value comes from].
  Done in migrations 0034 and 0036: claims, the rules and the manual lock,
  and the explain panel on the item page
  ([ADR 0030](adr/0030-reconciliation-claims-winner-rules-and-the-manual-lock.md)).
- 4.3 Policy for missing items, stale items and a safety stop [Missing items;
  Safety stop; Stale items].
  Done in migration 0037: grace runs and the policies `nothing`, `mark`,
  `retire` and `delete`, the safety stop, and the daily check of silent
  sources
  ([ADR 0032](adr/0032-reconciliation-missing-stale-and-safety-stop.md)).
- 4.4 CSV import moves onto the engine, with a column mapping step; a JSON
  bundle loader [XML data loader, as JSON]. Tenancy: the `organization`
  column of 2.7 maps to the owner, and an import stays inside the
  importer's write scope.
  Part 1 done in migration 0038: files are runs of file sources, with a
  column mapping, a plan, and an "all or nothing" apply; the seeded source
  "Import by hand" writes as the person, and the page "Import a CSV file
  with a column mapping"
  ([ADR 0033](adr/0033-reconciliation-mapped-csv-import-on-the-engine.md)).
  Part 2 done in migration 0039: the JSON bundle loader, through
  `POST /imports/bundle` and `python -m cairn.recon.load`
  ([ADR 0034](adr/0034-reconciliation-json-bundle-loader.md)).
- 4.5 A connector toolkit and the LDAP connector [Collector toolkit; Import
  people and teams from LDAP].
  Part 1 done in migration 0040: the toolkit `cairn.recon.sdk`
  ([docs/connectors.md](connectors.md)), the job `recon.collect` with a
  schedule per source, and `party.sync_parties` for people, teams and
  memberships
  ([ADR 0035](adr/0035-reconciliation-connector-toolkit-and-party-sync.md)).
  Part 2 done: the connector `ldap` (people, teams and memberships, keyed
  by `entryUUID` or `objectGUID`, TLS checked, paged searches), with the
  library `ldap3`, no migration
  ([ADR 0040](adr/0040-reconciliation-ldap-connector.md)).
- 4.6 vCenter connector (tested with `vcsim`) [Ready-made collectors].
  Done in migration 0045: the connector `vcenter` (clusters, hosts and
  VMs with their identifiers and links, template rules for CPU, memory and
  power state, owner rules on folder, resource pool and tags), with
  `pyvmomi`, tested against `vcsim` in the check image
  ([ADR 0041](adr/0041-reconciliation-vcenter-connector.md)).
- 4.7 OpenShift connector [Ready-made collectors].
  Done: the connector `openshift` (platform, nodes, namespaces, workloads
  and images; owner rules on a namespace label or name prefix), no migration
  ([ADR 0036](adr/0036-reconciliation-openshift-connector.md)).
- 4.8 A page that lists sync runs [Data synchronization dashboard].
  Done in migration 0041: the "Sync runs" page (filters by source and
  state, one run with its records, errors and change sets, approve and
  cancel, and the sources with no recent successful run). The same
  migration closes follow-ups of the reviews: the review queue hides the
  raw payload from those who may not read the records of the source, files
  sent by hand and not imported within 24 hours are cancelled by a daily
  job, and running a schedule by hand needs an administrator.

Phase 4 status: done.

Tanium, Qualys and Jira Assets connectors come after this roadmap, when the
owner has access details.

### Order of the next phases

The owner decided on 2026-12-10: after phase 5 come items 8.1, 8.2 and
8.10 of phase 8 (components, hand links and the API map), then phases 6
and 7. The rest of phase 8 comes after them.

### Phase 5: software inventory and CVEs

This is Cairn's main use case. It can start right after 4.2 if the owner
wants it sooner.

- 5.1 Software products, versions, installs on hosts and components inside
  applications, with CycloneDX SBOM upload [Software and software
  instances]. Done in migrations 0042 and 0043: packages and versions keyed
  by purl with a sort key per version scheme
  ([ADR 0037](adr/0037-software-inventory-purl-identity-and-version-keys.md)),
  software lists and the SBOM upload as runs of a source
  ([ADR 0038](adr/0038-software-lists-an-sbom-is-a-run-not-claims.md)), the
  "Software" page and the Software section of the item page.
- 5.2 Feed import from the internal mirror: OSV, NVD, CISA KEV, EPSS, then
  Red Hat CSAF ([ADR 0006](adr/0006-cve-feeds.md)). Done in migrations
  0044, 0048 and 0050: the mirror layout and the incremental import
  ([ADR 0039](adr/0039-feed-mirror-layout-and-incremental-import.md)), NVD
  and matching by CPE
  ([ADR 0044](adr/0044-nvd-feed-cpe-matching-and-feeds-that-disagree.md)),
  Red Hat CSAF VEX and the vendor feed rule
  ([ADR 0046](adr/0046-red-hat-csaf-vex-and-the-vendor-feed-rule.md)), and
  the "Feeds" page.
- 5.3 Matching, a CVE page ranked by business impact, and exposure over time.
  Tenancy: a unit sees its own exposure; an overseer and the IT department
  see every organization they cover, with a filter by organization. Done in
  migrations 0046, 0047 and 0049: matching per version and exposures per
  item ([ADR 0042](adr/0042-matching-per-version-exposures-per-item.md)),
  the ranking by business impact under tenancy
  ([ADR 0043](adr/0043-ranking-by-business-impact-under-tenancy.md)),
  decisions (VEX) and the trend
  ([ADR 0045](adr/0045-decisions-on-a-vulnerability-vex.md)).
- 5.4 Fixed versions and patches; licences as a simple class [Patches;
  Software licences]. Done in migrations 0051 and 0052: recommended
  upgrades and missing patches, read from the matches
  ([ADR 0047](adr/0047-fixed-versions-and-missing-patches-read-from-the-matches.md)),
  the class `software_licence` for licence contracts and the licences of
  SBOM components on the Software page
  ([ADR 0048](adr/0048-licences-a-class-pack-and-the-licences-of-sbom-components.md)).

Phase 5 status: done.

### Phase 6: search, data quality and reporting

Tenancy, for every item of this phase: filters, exports, saved queries,
audit results and dashboards follow the caller's read scope (2.9), and the
owner organization is a filter and a grouping field.

- 6.1 Filters on any attribute, an advanced search screen, search inside
  attributes [Advanced search; Global search; Query language, as filters].
  Design: [phase 6](design/phase6-search-quality-reporting.md). Part 1 done
  in migration 0056
  ([ADR 0052](adr/0052-one-filter-engine-compiled-in-the-database.md)): the
  filter engine (fields, groups, sort and paging) behind `POST /search/cis`,
  with no screen yet. Part 2 done in migration 0057
  ([ADR 0053](adr/0053-links-contacts-and-identifiers-in-filters.md)): link
  tests (3 levels deep, with a filter on the linked item and on the
  relationship, and a count), contact tests and `identifier:<kind>` fields.
  Part 3 done in migration 0058: search inside attributes (the key `text`,
  two trigram indexes, `GET /cis?everywhere=true`) and "Search in: Name /
  Everywhere" on the item list.
  Part 4 done: the search screen (`/search`, in the main navigation): class,
  words, conditions, groups, linked items, contacts, a sentence that reads
  the search back, columns, sort and pages; the search stays in the address
  of the page.
- 6.2 Export to CSV and Excel, also by URL [Export; Export from a URL].
  Done in migration 0059
  ([ADR 0054](adr/0054-export-streamed-from-one-statement.md)):
  `POST /exports/cis` writes the items of a query (up to 100,000) as CSV or
  Excel, as the rows come; code headers import again; formula protection
  in CSV; an "Export" panel on the search screen. The export of a saved
  search by URL came with 6.3.
- 6.3 Saved queries and favourites [Saved queries; Favourite searches].
  Done in migration 0060
  ([ADR 0055](adr/0055-reporting-module-saved-searches-are-definitions.md)),
  in the new module `reporting`: saved searches (private, shared with an
  organization by a writer of it, or with everyone by an administrator;
  read-only roles save private ones), stars, the versions of shared
  searches, `GET /saved-queries/{code}/items` (run as the caller) and
  `GET /saved-queries/{code}/export` (export by URL with a bearer token,
  in the log of API calls). Screens: "Save this search" on the search
  screen, "Saved searches", the page of a search, and "My searches" on the
  item list. A search that names what the model no longer has shows
  "Needs a fix".
- 6.4 Audit rules with results and error lists [Audit rules]. The
  screens and words say "Data quality" ("audit" is the log of API calls).
  Part 1 done in migration 0061
  ([ADR 0058](adr/0058-data-quality-rules-run-on-the-whole-cmdb.md)):
  data quality rules (a scope and a test of the filter engine), six
  example rules turned on, the job `reporting.quality_run` (every night
  and "Run now", in the worker on the whole CMDB, one statement per rule),
  findings with the organization of their item and `since`, daily counts
  kept for ever, and the API of the rules, the summary and the runs.
  Part 2 done in migration 0062: the error list of a rule
  (`GET /quality-rules/{code}/items`), its export to CSV and Excel (in the
  log of API calls), the rules an item breaks (`GET /cis/{ci_id}/quality`),
  the screens "Data quality" and the page of a rule, the rule editor for
  administrators (the condition builder of the search screen, with a live
  count), and a "Data quality" section on the item page. Every list and
  count holds only the items the reader may read.
- 6.5 The state of the CMDB at a past date [State at a past date].
  Part 1 done in migration 0064
  ([ADR 0057](adr/0057-past-state-is-read-from-history.md)): one item
  at a past date (`GET /cis/{ci_id}/state?at=...`), read from its history
  as the reader (only the periods when the item was in one of their
  organizations), with its attributes, relationships and identifiers of
  that time; the page "Item at a date" and a link on each line of the
  history of an item. Contacts, software, impact and `last_seen_at` are
  not shown at a date. Part 2 done in migration 0065: the key `at` of a
  query of the filter engine, so the search page (field "As of", kept in
  the address), the saved searches and the export work as of a date, from
  the same history and with the same rules. Contact tests and
  `last_seen_at` are refused at a date.
- 6.6 Dashboards with counts and charts [Dashboards].
  Part 1 done in migration 0066
  ([ADR 0059](adr/0059-dashboards-are-widgets-computed-as-the-caller.md)):
  dashboards of widgets over queries of the filter engine (a count, counts
  per value of a field as bars or a line of months, the first rows, the
  data quality errors per rule), computed in one statement as the reader,
  so a shared dashboard gives each unit its own numbers; the seeded
  "Overview" shared with everyone; sharing as for saved searches, checked
  by the database; `GET /dashboards`, `GET /dashboards/{code}` and
  `GET /dashboards/{code}/data`; the pages "Dashboards" and one dashboard
  with plain SVG charts and their numbers in tables. A widget that no
  longer runs shows "Needs a fix". Part 2 done in migration 0067: the
  editor (add, change, move and remove widgets; a saved search or conditions
  defined here; the field of the groups, bars or a line; the numbers before
  a save), `POST /dashboards`, `PATCH` and `DELETE /dashboards/{code}`,
  `POST /dashboards/preview`, and stars on dashboards ("My dashboards" on
  the item list). Every role may make its own dashboards.
- 6.7 Bulk modify and delete, copy an object, templates, and a preview before
  delete [Bulk modify and delete; Copy an object; Create from templates;
  Delete preview].
  Part 1 done in migration 0068
  ([ADR 0060](adr/0060-bulk-delete-after-a-preview-all-or-nothing.md)):
  the preview of a delete (`GET /cis/{ci_id}/delete-preview`: the
  relationships deleted with the item, what depends on it, and what else
  goes away, counted by each module) and the bulk delete
  (`POST /bulk/cis/delete`: a list of ids or the results of a query, at
  most 2,000; a preview without `apply`; with it, one change set with a
  required reason, all or nothing, 409 when the items changed since the
  preview). Screens: tick boxes and "Delete" actions on the search page,
  the page "Delete items" in three steps, and the preview in the delete
  of the item page.
  Part 2 done in migration 0069 (same ADR): the bulk modify
  (`POST /bulk/cis/update`: lifecycle, organization, criticality, product
  models and attributes; a preview with the old and new values, the items
  refused and why, and the number of items that get the lock against the
  sources; then one change set with a required reason, all or nothing,
  409 when the items changed). Screens: "Change" actions on the search
  page and the page "Change items" in three steps.
  Copy done in migration 0070: `POST /cis/{ci_id}/copy` and the "Copy"
  action of the item page; the copy takes the fields and attributes, and on
  request the contacts and the relationships of chosen types, never the
  identifiers, the values that must be unique or the history.
  Part 4 done in migration 0071
  ([ADR 0063](adr/0063-templates-of-items-outside-the-data-model.md)):
  templates of items (`catalog.ci_template`, with its history): a class,
  an organization (or every organization) and the values of a new item,
  checked against the data model. `GET`, `POST /templates`, `GET`,
  `PATCH`, `DELETE /templates/{code}`. Administrators manage every
  template; a writer manages those of its organizations and classes.
  Screens: the page "Templates", "Start from a template" on the form of a
  new item, and "Save as template" on the item page.

### Phase 7: collaboration and notifications

- 7.1 Attachments and web links, dated notes [Attachments; Rich text and case
  logs].
- 7.2 Events, triggers and webhooks [Triggers; Webhooks]. Tenancy: an
  event carries the owner organization, and a subscription only gets the
  events of the organizations it may read.
- 7.3 Email and in-app notifications, mentions, alerts before a date
  [Email notifications; In-app notifications; Mentions; Alerts before a date].
- 7.4 Links to tickets in an external tool, with a URL template [Link a CI
  to a ticket].
- 7.5 French user interface and a dark theme [Translated user interface;
  Themes].

Phase 7 status (2026-12-18): steps 1 to 10 are built, reviewed and on
`main`, one pull request per step:

- Step 1, notes and web links: done (migration 0079, ADR 0067).
- Step 2, files on an item: done (migration 0080, ADR 0068).
- Step 3, ticket links with a URL template: done (migration 0081,
  ADR 0069).
- Step 4, events read from history by the worker: done (migration 0082,
  ADR 0070).
- Step 5, outbound guard and signed webhooks: done (migration 0083,
  ADR 0071).
- Step 6, triggers with a scope and a condition: done (migration 0084,
  ADR 0072).
- Step 7, notifications in Cairn (the bell): done (migration 0085,
  ADR 0073).
- Step 8, email: done (migration 0086, ADR 0074).
- Step 9, mentions in notes: done (migration 0087, ADR 0075).
- Step 10, alerts before a date: done (migration 0088, ADR 0076).
- Step 13, operator guide, existing Keycloak, restore and load tests: done.
- Step 14, monitoring guide and network policy: done.
- Steps 11 and 12 (French): not started, after the new screens of
  phase 9. Step 15 (user guides): on hold (owner, 2026-12-18). The plan is in
  `docs/design/phase7-steps-11-15.md`.

### Phase 8: application delivery sources and API map

The design is in `docs/design/application-sources-and-api-map.md` (section
7). It needs 4.1 to 4.5, 4.7 and 3.5; 8.6 also needs 5.1. Items 8.1, 8.2
and 8.10 come right after phase 5 (see "Order of the next phases"); they
work with hand links only, before any connector. The other items come
after phase 7.

- 8.1 Class `component`, its identifier kinds, `instance_of` links, and
  the components on the application page. Done in migration 0053: the
  class, `instance_of` with impact to the instance, the keys of the
  delivery tools and Git addresses in one form
  ([ADR 0049](adr/0049-components-and-instance-of.md)), and the
  "Components" section of the application page.
- 8.2 Record links (`recon.record_link`), refusals, the "Sources" tab, the
  "Link a source" dialog and the "Records to link" page. Done in migration
  0054: links by hand with a role, refusals, their history, the "Linked
  records" section of the item page and the page "Records to link"
  ([ADR 0050](adr/0050-record-links-by-hand.md)).
- 8.3 A generic REST connector, with allowed hosts, "Test" and "Dry run".
- 8.4 A Git connector that reads `.cairn.yaml` (components only).
- 8.5 An Artifactory connector and deploy records.
- 8.6 An Xray connector: SBOMs into the vulnerability module.
- 8.7 A SonarQube connector.
- 8.8 An RHACS connector (deployments, images, risk).
- 8.9 Suggestions and rules for links.
- 8.10 Class `api`, `provides` and `consumes` with attributes, the API page,
  the API map view and declarations by hand. Done in migration 0055: the
  class, the two types with the attributes of a consumer, the criticality
  of a consumer in the impact walk
  ([ADR 0051](adr/0051-apis-provides-consumes-and-optional-consumers.md)),
  and the "APIs" section of the item page with the API map. Then (owner,
  2026-12-16): where an API runs, the APIs of an application, an
  application as a fallback provider and two quality rules (migration 0072,
  [ADR 0065](adr/0065-an-application-may-provide-an-api.md)).
- 8.11 API declarations from `.cairn.yaml`, and instance links per
  environment.
- 8.12 Observed flows and an "API map gaps" report.

### Phase 9: usability first

The next phase (owner, 2026-12-18): it comes before the rest of phases 7 and
8. User experience is the most important point of Cairn: what can be automated
is automated, and what stays manual is easy. The remarks of the owner, the
findings, the steps with their proof and more ideas are in
[phase9-usability.md](design/phase9-usability.md).

- 9.1 Fixes before the first installation.
- 9.2 50,000 items: a seed, the slow queries, and a SQL review at the end of
  each phase.
- 9.3 Review of every screen, and mock-ups for the owner.
- 9.4 A short item page, without "All sections" and without a flash between
  tabs.
- 9.5 Space, alignment and long names on every screen.
- 9.6 A form for each connector, a connection test and credentials.
- 9.7 A time line instead of a date field.
- 9.8 End of support dates from an endoflife.date mirror.
- 9.9 Locations of networks, and a Redfish connector.
- 9.10 A PostgreSQL cluster with several hosts and a read-only address.
- 9.11 Product owners edit only their own applications.
- 9.12 "My applications" as the home page of a product owner.
- 9.13 Proposals to confirm instead of forms to fill in.
- 9.14 A yearly check in one click.
- 9.15 Releases: reproducible, idempotent, signed, with an SBOM. Before the
  first installation.
- 9.16 Network devices: LibreNMS in the lab with simulated devices, a LibreNMS
  connector, then the applications behind each virtual server of a BIG-IP.

## Dependencies

- 1.1 comes before every other write feature: changes need a real actor, and
  rights need roles.
- 2.4 needs 1.3, 2.3 and 2.8: a signed-in user maps to a person who is a
  contact of the CI, inside their write scope.
- 2.7 needs 2.1; 2.8 needs 1.3, 2.2 and 2.7; 2.9 needs 2.8.
- 3.3 comes before 4.1: identification rules read `ci_identifier`.
- 0.2 comes before 4.x, 5.2, 6.4 and 7.x: sync runs, feed imports, audits
  and notifications run as jobs.
- 2.2 comes before 4.5: LDAP needs the people and team tables.
- 3.2 comes before 5.1: software products reuse product models for end of
  life.
- 2.3, 5.1 and 5.2 come before 5.3: ranking needs criticality, inventory and
  feeds.
- 6.1 comes before 6.2, 6.3, 6.4 and 6.6: they all use the same filters.
- 7.2 comes before 7.3.

## Main design choices

These are directions. Each big item gets its own ADR when it starts.

- **Sign-in.** One FastAPI dependency checks tokens against the realm's keys
  ([ADR 0007](adr/0007-authentication.md)). Tests sign their own tokens with
  a test key. End-to-end tests use a small test issuer inside the test app,
  so the real code flow runs without Keycloak in CI. A setting turns
  authentication on; production refuses to start without an issuer. The
  existing tests keep running in the open mode, because test files are
  append-only.
- **Rights in the database.** Each request tells PostgreSQL the actor and
  roles; write functions check them and fail with one error code that the
  API turns into 403.
- **People are not CIs.** Organizations, teams and people live in their own
  `party` module and tables. They have no lifecycle and no impact, and
  people are personal data. Locations stay CIs, because a datacenter failure
  has impact.
- **Tenancy.** Every CI belongs to one organization; a tenant is an
  organization with its subtree, and the IT department is one too. Grants
  per person or team on an organization subtree give read or write; an
  overseer has grants on several organizations or a parent. Triggers check
  writes, row level security filters reads, and organizations marked
  `shared_read` are readable by all. Impact walks the whole graph and masks
  what the caller may not see, so its answer stays right
  ([ADR 0017](adr/0017-tenancy-every-ci-belongs-to-one-organization.md)).
- **Reconciliation is set-based SQL.** Connectors only write raw records. One
  SQL function applies a run: identify, store claims, choose winners, write
  CIs in one change set. Ambiguous matches go to a review queue and are never
  merged on their own.
- **Installed software is not a CI.** Thousands of hosts with hundreds of
  packages would flood the CI table. A `vuln` module keeps products,
  versions, installs and components keyed by purl or CPE. Versions are
  turned into sortable keys per ecosystem (Maven, PEP 440, semver, RPM), so
  matching is one SQL join.
- **One filter engine.** Search, saved queries, audit rules, dashboards and
  export all use the same JSON filter, checked against the metamodel and
  turned into one SQL statement.
- **Jobs without a new service.** A job table claimed with
  `FOR UPDATE SKIP LOCKED`, schedules stored as data, and a worker that is
  the same image with another command.

## Default answers to open questions

Work goes on with these defaults. The owner can change any of them.

1. **What does "owns an application" cover?** The owner contact (a person,
   or a team the person is in) on the application and on its instances.
2. **Low-priority rows with no persona (storage, racks, IP inventory,
   licences)?** Built as small, data-only class packs, late in phase 3.
3. **CVE scenario before the connectors?** Yes: phase 5 may start after 4.2.
4. **Attachments?** Stored in PostgreSQL with a 10 MB limit per file.
5. **Qualys is hosted by Qualys.** Not imported until the owner decides how
   the no-cloud rule applies.

## Risks

- About 55 pull requests. Keep class packs and small UI items small.
- Sign-in arrives in a code base built without it. Every endpoint changes.
- Wrong version comparison gives wrong CVE answers, the worst failure for
  Cairn. Each ecosystem needs a test set of versions.
- Reconciliation mistakes can merge or retire real CIs. The review queue and
  the safety stop are required, not optional.
- Read leak across tenants. One query that skips the row level security
  (a security definer function, a report, an export, a cache) shows one
  unit's items to another. Every read path of 2.9 and later needs a test
  that tries to read across tenants.
- Parity can push out the vision. Phases 3.5, 6.6 and 7 serve the iTop list
  more than the four personas, so they come last.
