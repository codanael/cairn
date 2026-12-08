# iTop features compared with Cairn

- Date: 2026-12-08
- Cairn version checked: `main` at commit `a70323c` (after PR #34 create and edit, PR #35 CSV import, PR #36)
- iTop version checked: 3.2 (current stable), with notes on 3.3 (announced September 2026)

This page lists the features of iTop, the leading open-source on-prem CMDB and
ITSM tool, and says for each one if Cairn has it today. It is reference
material: it does not change the scope in [vision.md](../vision.md). Where
the vision puts a feature out of scope (for example ITSM tickets), this page
says so.

## How to read the tables

| Mark | Meaning |
|---|---|
| **Have** | Cairn does it today, in the API and, if it says so, in the UI. |
| **Partial** | Cairn does part of it, or only in the API, or only in a simpler form. |
| **Missing** | Cairn does not do it. |
| **Out of scope** | Cairn does not plan it: [vision.md](../vision.md) says Cairn is not an ITSM tool. |

The **iTop edition** column says where the feature comes from:

- **Core**: in the free, open-source iTop (AGPL v3), also called iTop Community.
- **Free ext.**: a free extension from the iTop Hub store.
- **Paid**: only with a Combodo subscription (offers named Community, Atelier
  and Forge, with Bronze, Silver or Gold support). Combodo does not publish
  prices; ask their sales team for a quote.

The **Priority** column, only for missing or partial CMDB features, says how
much the gap matters for Cairn's goal (the CVE scenario in
[vision.md](../vision.md)): **High**, **Medium** or **Low**.

## Summary

Cairn already has a strong core: a metamodel stored as data, typed
relationships with rules, impact analysis that knows about high availability,
full history with who and why, and a CSV import that checks before it
writes. On these points Cairn is at the level of iTop, and on impact
analysis it goes further.

The biggest gaps for a CMDB (not for ticketing) are:

1. **Sign-in and access rights.** No authentication yet; anyone who reaches
   the API can write. ADR 0007 decides OIDC with Keycloak, but it is not
   built.
2. **Reconciliation from several sources.** iTop has a full data
   synchronization engine. Cairn's CSV import matches only by class and name.
   Identifiers, source claims and "which source wins" rules are designed in
   the [data model](../data-model.md) but not built.
3. **Software inventory and CVE matching.** iTop has software, software
   instances, licences and patches, but no CVE matching. Cairn needs both and
   has neither yet. This is Cairn's main use case.
4. **People, teams, organizations and locations.** iTop links every CI to an
   owner organization, contacts, teams and a location. Cairn has none of these
   as first-class objects, so "who owns this?" cannot be answered.
5. **Impact analysis in the UI.** The API computes impact and single points of
   failure, but the UI does not show them. iTop shows a graph.
6. **Data quality audit.** iTop has audit rules (for example "server without
   owner"). Cairn has none.
7. **Export and saved queries.** iTop exports any list to CSV, Excel or PDF
   and stores queries. Cairn has no export and no query language.

Counts over the 131 rows below: Have 25, Partial 17, Missing 68,
Out of scope 21. Most missing rows are small; the list above is what matters.

## 1. Data model and metamodel

| iTop feature | iTop edition | Cairn | Priority | Notes |
|---|---|---|---|---|
| Class tree with inheritance (abstract and concrete classes) | Core | **Have** | | `ci_class` with an `ltree` path; abstract classes cannot be created. |
| Attributes per class, inherited by sub-classes | Core | **Have** | | `attr_def` and the `class_attr_effective` view. |
| Typed attributes (string, text, int, decimal, date, enum, IP, URL, email, phone, etc.) | Core | **Partial** | Low | Cairn has string, text, int, decimal, bool, date, timestamp, enum, ip, cidr, mac, ci_ref, json. No URL, email, phone, password, file, image, duration or HTML types. |
| Required attributes | Core | **Have** | | `is_required`, checked in the database. |
| Uniqueness rules (for example "no two servers with the same serial") | Core | **Missing** | Medium | Designed (`ci_identifier` in the reference schema), not built. Today two CIs can share a name. |
| Lookup lists ("typology": brands, models, OS family, OS version) | Core | **Partial** | Medium | Cairn uses enum attributes. No editable lookup tables. |
| Brand and model (product model) separate from the device | Core | **Missing** | Medium | Designed as `product_model` (data model principle 3), not built. Needed for end-of-life dates. |
| Hardware and OS end-of-life dates | Core (3.3) | **Missing** | Medium | New in iTop 3.3. Useful for risk. |
| Change the data model without code | Paid (iTop Designer) | **Partial** | | In Cairn the metamodel is data: a new class is an SQL insert, no code. But there is no screen or API to add classes, attributes or rules. In free iTop, you change the model with XML files and run setup again. |
| Lifecycle states of a CI | Core | **Have** | | `lifecycle_state` table: planned, ordered, in stock, active, maintenance, retired, disposed. |
| State machine with allowed transitions and actions on transition | Core | **Missing** | Low | Cairn allows any state change. iTop uses state machines mostly for tickets. |
| Business criticality on CIs | Core | **Missing** | High | Needed to rank CVEs by business impact. Can be added as an attribute (data, no migration). |
| Obsolescence flag (old items hidden by default, with a rule per class) | Core | **Partial** | Low | Lifecycle `retired` and `disposed` exist, but lists do not hide them. |
| Archive mode (keep old objects out of normal searches) | Core | **Partial** | Low | Soft delete keeps rows and history; there is no "show archived" view. |
| Hierarchical keys (trees such as organization or location trees) | Core | **Missing** | Low | Possible with `contains` relationships, but no tree view. |
| Multi-language data (translated values) | Paid (Data localizer) | **Missing** | Low | |

## 2. CI classes provided out of the box

| iTop feature | iTop edition | Cairn | Priority | Notes |
|---|---|---|---|---|
| Servers, VMs, hypervisors, farms (virtualization) | Core | **Have** | | Server, virtual machine, VMware, Red Hat and Windows clusters. No hypervisor class: a VM `runs_on` a server. |
| Containers (container hosts, clusters, applications, images) | Core (3.3) | **Partial** | Medium | `openshift_workload` with `replicas`. No image or namespace classes. |
| Applications, application solutions, business processes | Core | **Have** | | Application, application instance, business service. |
| Software, software instances (DB servers, middleware, web servers, PC software) | Core | **Partial** | High | One `software` class with vendor and version. No installed instance, no library inside an application. This is the base of the CVE scenario. |
| Database schemas and DB servers | Core | **Partial** | Low | `database_instance` only, no schema class. |
| Software licences, OS licences | Core | **Missing** | Low | Not in Cairn's vision. |
| Patches (OS and software patches) | Core | **Missing** | Medium | Linked to CVE remediation. |
| Network devices, interfaces, VLANs, subnets | Core | **Missing** | Low | Only `connected_to` between hosts. |
| IP address management (IPAM, DNS, DHCP) | Free ext. (TeemIP) | **Missing** | Low | |
| Storage (SAN, NAS, volumes, file systems, tape) | Core | **Missing** | Low | |
| Datacenters, racks, enclosures, power (PDU, power source) | Core, rack view: Free ext. / Paid | **Partial** | Low | `datacenter` class and `located_in`. No racks or power. |
| Cable management | Free ext. | **Missing** | Low | |
| End-user devices (PCs, phones, tablets, printers) | Core | **Missing** | Low | Laptops are in the estate, but not a priority. |
| Data flows between applications | Core (3.3) | **Partial** | Low | `depends_on` and `connected_to` between instances, no flow attributes (protocol, port). |
| CI groups (free groups of CIs) | Core | **Missing** | Low | |

## 3. Relationships and impact analysis

| iTop feature | iTop edition | Cairn | Priority | Notes |
|---|---|---|---|---|
| Typed links between CIs with rules on which classes can link | Core | **Have** | | `rel_type` and `rel_rule`, checked in the database, with inheritance. |
| Links that carry their own attributes (link classes) | Core | **Missing** | Low | `ci_rel` has no attribute column. |
| Impact analysis ("what is impacted if this fails") | Core | **Have** | | `GET /cis/{id}/impact`, one SQL query, stops on cycles, under 200 ms on 10,000 CIs. |
| Dependency analysis ("what does this depend on") | Core | **Missing** | Medium | Only the impact direction exists. |
| Redundancy in impact (a CI stays up if enough providers work) | Core | **Have** | | Cairn goes further: `down` or `degraded`, HA modes, `keeps_working`, `unknown` when data is missing. |
| Single points of failure report | Not in iTop | **Have** | | `GET /reports/single-points-of-failure`. iTop has no such report. |
| Graphical impact view (graph you can explore, export to PDF) | Core | **Missing** | High | Cairn's UI shows the relationships of one CI as a list, and no impact view. |
| Impact of several CIs failing together | Core (from a ticket) | **Have** | | `also_failing` parameter. |
| Impact computed on tickets (incident lists impacted services) | Core | **Out of scope** | | Cairn has no tickets. |

## 4. Data import, synchronization and reconciliation

| iTop feature | iTop edition | Cairn | Priority | Notes |
|---|---|---|---|---|
| Interactive CSV import with column mapping and a preview | Core | **Have** | | `/ui/import`: check first, then import, all or nothing. Cairn needs fixed column names; there is no column mapping step. |
| CSV import from the command line or over HTTP | Core | **Have** | | `POST /imports/cis` and `POST /imports/relationships`. |
| Choose the matching keys (reconciliation keys) per import | Core | **Partial** | High | Cairn always matches by class and name (case ignored). The spec says this is temporary. |
| Import of linked objects by an attribute of the target | Core | **Partial** | Medium | Relationship import finds both ends by class and name only. |
| XML data loader (load a full set of related objects) | Core | **Missing** | Low | |
| Data synchronization engine (sources, replicas, scheduled runs) | Core | **Missing** | High | iTop keeps a replica per source row. Cairn's design has `source_record` and `ci_attr_claim`, not built. |
| Per-field policy: source wins, fill only if empty, or protect from the source | Core | **Missing** | High | Cairn's design: `recon_rule` per class and attribute, and manual edits as a lock. Not built. |
| Policy for missing items: ignore, mark obsolete, delete after a delay | Core | **Missing** | High | Cairn has `last_seen_at` columns but nothing uses them yet. |
| Safety stop when a run would remove everything | Core | **Missing** | Medium | |
| Explain where a value comes from | Partial in iTop (replica view) | **Missing** | High | A Cairn principle ("explain the decision"), not built. |
| Ready-made collectors (vSphere, Microsoft Graph, Azure, LDAP/AD, OCS Inventory, Ansible, GLPI) | Free ext. | **Missing** | High | Cairn's next sources: LDAP, vCenter (vcsim), OpenShift. |
| Collector toolkit to write new collectors | Free ext. | **Missing** | Medium | |
| Data synchronization dashboard | Free ext. | **Missing** | Low | |

## 5. History and audit trail

| iTop feature | iTop edition | Cairn | Priority | Notes |
|---|---|---|---|---|
| History of every change (who, when, old and new value) | Core | **Have** | | `ci_history` and `ci_rel_history` with a diff, shown on the CI page. |
| Reason and ticket attached to a change | Partial in iTop | **Have** | | Cairn records actor, reason and ticket on each change set. iTop records the user and the origin (UI, import, sync, REST). |
| Origin of a change (UI, CSV, sync, REST) | Core | **Partial** | Low | Not stored as a field; only visible from the reason text. |
| State of the CMDB at a past date | Not in iTop | **Partial** | Medium | In the vision. The data exists (snapshots), but there is no "as of" query. |
| Log of API calls | Core | **Missing** | Low | OpenTelemetry traces exist, but no audit log table. |

## 6. Data quality

| iTop feature | iTop edition | Cairn | Priority | Notes |
|---|---|---|---|---|
| Audit rules written as queries, grouped in categories, with results and error lists | Core | **Missing** | High | For example "application without owner", "server not seen for 30 days". Cheap to build in SQL. |
| Integrity checks on save | Core | **Have** | | Type checks, required attributes and relationship rules in the database. |
| Concurrent edit protection | Core (lock while editing) | **Have** | | `row_version`, the API answers 409. |
| Duplicate detection | Core (uniqueness rules) | **Missing** | Medium | See uniqueness rules. |
| Stale items (not seen by any source for a while) | Core (via sync) | **Missing** | Medium | `last_seen_at` exists but is not filled or used. |

## 7. Search, lists and reporting

| iTop feature | iTop edition | Cairn | Priority | Notes |
|---|---|---|---|---|
| Global search on all objects | Core, faster: Paid | **Partial** | Low | Search by name with a class filter. No search in attributes. |
| Advanced search with criteria on any attribute | Core | **Missing** | Medium | |
| Query language (OQL) to ask any question | Core | **Missing** | Medium | The API could offer filters on attributes. A full query language is a big task. |
| Saved queries (query phrasebook) | Core | **Missing** | Low | |
| Export to CSV, Excel, PDF, XML, HTML | Core | **Missing** | Medium | Risk managers and the RSSI need to report. |
| Export from the command line or a URL (for Power BI and others) | Core | **Missing** | Low | The REST API can be used. |
| Dashboards with charts (pie, bar, group by, counts) | Core | **Missing** | Medium | |
| Kanban, Gantt and calendar views | Paid | **Missing** | Low | |
| Print a CI page | Core | **Missing** | Low | |
| Favourite searches and shortcuts in the menu | Core | **Missing** | Low | |

## 8. User interface

| iTop feature | iTop edition | Cairn | Priority | Notes |
|---|---|---|---|---|
| List, detail, create, edit and delete for every class | Core | **Have** | | PR #34. |
| Add and remove links from a CI page | Core | **Have** | | PR #34. |
| Bulk modify and bulk delete from a list | Core | **Missing** | Medium | Only by CSV import for updates; no bulk delete. |
| Copy an object | Free ext. (Object copier) | **Missing** | Low | |
| Attachments and documents (files, notes, web links) on a CI | Core | **Missing** | Low | |
| Rich text fields and case logs (dated comments) | Core | **Missing** | Low | |
| Mentions of people in comments | Core | **Missing** | Low | |
| Translated user interface (about 15 languages) | Core | **Missing** | Low | English only. The owner may want French. |
| Themes (dark mode) | Core | **Missing** | Low | |
| Read-only console access | Core (3.3) | **Missing** | Medium | Comes with access rights. |

## 9. Security and access

| iTop feature | iTop edition | Cairn | Priority | Notes |
|---|---|---|---|---|
| Local accounts with password policy | Core | **Out of scope** | | ADR 0007: Cairn never sees passwords. |
| LDAP / Active Directory sign-in | Core | **Missing** | High | ADR 0007 goes through Keycloak, which federates AD. |
| Single sign-on (CAS, SAML, OpenID Connect) | Core (CAS), Free ext. (OIDC, SAML) | **Missing** | High | ADR 0007 decides OIDC with Keycloak. Not built: the UI asks the person to type their name. |
| Multi-factor authentication | Ext., more methods: Paid | **Out of scope** | | Keycloak would do it. |
| Brute-force protection | Core | **Out of scope** | | Keycloak would do it. |
| Profiles (roles) with rights per class and action | Core | **Missing** | High | ADR 0007 lists the roles; nothing is checked yet. |
| Rights limited to some organizations (multi-tenant silos) | Core | **Missing** | Medium | ADR 0007: a product owner may change only the applications they own. |
| Department silos | Paid | **Out of scope** | | |
| API users with a special profile and tokens | Core | **Missing** | High | ADR 0007: client credentials for jobs. |

## 10. People, organizations and locations

| iTop feature | iTop edition | Cairn | Priority | Notes |
|---|---|---|---|---|
| Organizations (customers, providers, departments) as a tree | Core | **Missing** | High | Needed for ownership and for rights. |
| People and teams, with a manager | Core | **Missing** | High | "Who owns this application?" is a main question of the personas. |
| Contacts linked to a CI with a role (owner, support team) | Core | **Missing** | High | The vision lists owners and support groups from AD. |
| Locations (sites, buildings) linked to CIs | Core, tree: Paid | **Partial** | Low | Datacenters only. |
| Import people and teams from LDAP / AD | Free ext. (LDAP collector) | **Missing** | High | In the vision as a next source. |

## 11. API and integration

| iTop feature | iTop edition | Cairn | Priority | Notes |
|---|---|---|---|---|
| REST API: read, create, update, delete any object | Core | **Have** | | With an OpenAPI contract, which iTop does not provide. |
| REST: get related objects (impact or dependencies) | Core | **Have** | | Impact, relationships and single points of failure. |
| REST: preview of a delete (what else would be deleted) | Core | **Missing** | Low | Cairn deletes the relationships of a deleted CI, but does not show a preview. |
| REST: move a ticket through its states (apply stimulus) | Core | **Out of scope** | | Tickets only. |
| REST: check credentials | Core | **Missing** | Medium | Comes with sign-in. |
| Webhooks to other tools on events | Free ext. (Webhook integrations) | **Missing** | Low | |
| Chat notifications (Slack, Teams, Rocket.Chat, Google Chat) | Free ext. | **Missing** | Low | |
| Exchange cases with other ITSM tools | Paid | **Out of scope** | | |
| Link a CI to a ticket in an external tool | Core (with its own tickets) | **Partial** | Low | Cairn stores a ticket reference on each change set, as the vision says. |
| AI / LLM connection base | Core (3.3) | **Missing** | Low | Not in the vision. |

## 12. Notifications and automation

| iTop feature | iTop edition | Cairn | Priority | Notes |
|---|---|---|---|---|
| Triggers (on create, on update, on state change, on threshold) with actions | Core | **Missing** | Low | Could be useful later: "a new CVE hits a critical service". |
| Email notifications | Core | **Missing** | Low | |
| In-app notifications (newsroom) | Core | **Missing** | Low | |
| Alerts before a date (end of warranty, end of contract) | Paid | **Missing** | Low | |
| Scheduled background jobs (cron) | Core | **Missing** | Medium | Needed for scheduled imports and CVE feed updates. |
| Create objects from rules or templates | Free ext. | **Missing** | Low | |

## 13. ITSM processes (out of Cairn's scope)

[vision.md](../vision.md) says Cairn links to tickets but does not replace the
ticketing tool. These iTop features are listed for completeness only.

| iTop feature | iTop edition | Cairn |
|---|---|---|
| User requests and service desk | Core | **Out of scope** |
| Incident management | Core | **Out of scope** |
| Problem management and known errors | Core | **Out of scope** |
| Change management (normal, emergency, routine) | Core | **Out of scope** |
| Service catalogue, service families, SLAs and SLTs | Core | **Out of scope** |
| Customer and provider contracts | Core | **Out of scope** |
| Approval processes | Free ext. / Paid | **Out of scope** |
| Self-service user portal | Core | **Out of scope** |
| FAQ and knowledge base | Core, advanced: Paid | **Out of scope** |
| Mail to ticket | Free ext. | **Out of scope** |
| Customer surveys | Free ext. | **Out of scope** |
| Time tracking, project and release management | Paid | **Out of scope** |

Two of these touch the CMDB and may come back later: **business services**
(Cairn has the class, without SLAs) and **contracts** (support and end of
support dates matter for risk).

## 14. Platform and operations

| iTop feature | iTop edition | Cairn | Notes |
|---|---|---|---|
| Runs fully on-prem | Core | **Have** | Both do. iTop also sells SaaS. |
| Tech stack | PHP 8.1+, MySQL or MariaDB, Apache or Nginx | Python 3.14, FastAPI, PostgreSQL 18, Angular, OpenShift | The vision rejects PHP and MySQL. |
| Setup and upgrade wizard | Core | **Have** | Cairn: versioned migrations run by a Helm job. |
| Built-in backup and restore | Core | **Out of scope** | The external PostgreSQL is backed up by the DBA. |
| Horizontal scaling and high availability | Not built in (one PHP app, sessions) | **Have** | Cairn is stateless, several replicas behind a load balancer. |
| Observability (traces, metrics) | Logs only | **Have** | OpenTelemetry. |
| Extension store and module system | Core (iTop Hub) | **Out of scope** | Cairn is one product, not a platform. |
| Licence | AGPL v3, paid subscription for extras | In-house | |

## What Cairn does better than iTop today

- **Impact with high availability.** Cairn knows HA modes, VMware HA,
  replicas and datacenters, and says `stops`, `keeps_working` or `unknown`.
  iTop's redundancy setting is a minimum number or percentage of working
  providers, set per relation.
- **Single points of failure report.** Not in iTop.
- **Change reason and ticket on every change.** iTop records who and when, not why.
- **Import that checks first and writes all or nothing.** iTop's CSV import
  has a simulation, but its data synchronization writes row by row.
- **OpenAPI contract, stateless API, OpenTelemetry, PostgreSQL.** A stack the
  team runs, and one that scales out.

## Recommended order for the CMDB gaps

This is a suggestion for the owner, not a decision.

1. **Sign-in and roles** (ADR 0007): every other write feature needs a real
   actor and rights.
2. **People, teams and owners** from LDAP: answers "who owns this?" and is a
   next source in the vision.
3. **Identifiers and reconciliation** (data model principles 5 and 6): needed
   before a second real source, or the CMDB fills with duplicates.
4. **Software inventory and CVE matching**: the main use case.
5. **Business criticality** attribute and **impact view in the UI**, so a CVE
   can be ranked by business impact on screen.
6. **Audit rules** and **CSV export** for the risk manager and the RSSI.

## Sources

- Combodo, iTop features: <https://combodo.com/features/>
- Combodo, offers and services: <https://combodo.com/?p=3779>
- iTop source code and README: <https://github.com/Combodo/iTop>
- iTop Hub store, advanced and premium extensions:
  <https://store.itophub.io/en_US/taxons/advanced>,
  <https://store.itophub.io/en_US/taxons/premium>
- Webhook integrations extension:
  <https://store.itophub.io/en_US/products/combodo-webhook-integration>
- Overview of iTop's code (data model, synchronization, REST):
  <https://www.greptile.com/grepository/combodo/itop>
- iTop 3.3 announcement (September 2026):
  <https://www.solutions-numeriques.com/?p=250137>
- Cairn: [vision](../vision.md), [data model](../data-model.md),
  [ADR 0007](../adr/0007-authentication.md),
  `openspec/specs/cmdb-core/spec.md`, `openspec/specs/web-ui/spec.md`,
  `openapi.json`, `src/cairn/migrations/`.
