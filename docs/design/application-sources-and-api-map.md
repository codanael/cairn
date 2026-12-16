# Design: link an application to its delivery sources, and map in-house APIs

- Date: 2026-12-09
- Status: proposal; the owner answered every question on 2026-12-10
  (section 9). Analysis and design only, no code.
- Asked by the owner on 2026-12-09, "for later".

## 0. Summary

The owner asked for two things:

1. **Link one application to its data in the delivery tools**: Git
   repositories, JFrog Artifactory and Xray, SonarQube, OpenShift or JAR
   files on Linux, and RHACS. The names are often different in each tool,
   so a person must be able to link these sources by hand. Cairn can also
   suggest links.
2. **Map the in-house APIs that depend on each other.**

The short answer:

- **Reuse phase 4.** Each tool is a *source* of the reconciliation engine
  (roadmap 4.1 to 4.5). Its objects (a repository, a Sonar project, a
  Docker image, an RHACS deployment) land as raw records
  (`recon.source_record`). We do not build a second import system.
- **Runtime things become items, build-time things stay records.** A
  workload, an image, a JAR deployment on a host have impact when they
  fail: they are items (CIs). A Git repository, a Sonar project or an
  Artifactory package do not fail at run time: they stay records of their
  source, linked to an item. Their useful numbers (quality gate, number of
  critical CVEs) are shown on the item and some become attributes.
- **A new item level: the component.** An application has several
  components (an Angular front end, a Java back end, a batch). A component
  is what one repository builds into one artifact. It is the natural place
  to attach a repository, a Sonar project and an Artifactory package.
- **Link once by hand, the rest follows by hashes.** Names differ between
  tools, but some keys do not: an image digest, the SHA-256 of a JAR, a Git
  URL. A person links the anchor (usually the repository) to a component.
  Cairn then follows the exact keys to find the builds, the images, the
  workloads and the RHACS data. Name likeness (from 3.3) is only a weak
  hint.
- **Suggestions, never silent links.** Cairn proposes links with a reason
  ("same image digest as workload X"). A person accepts or refuses. A
  refusal is remembered.
- **APIs are items too.** A new class `api` (one per contract and major
  version). A component `provides` an API, another component `consumes`
  it. The impact walk (2.5) then goes from a provider, through the API, to
  every consumer. Per environment, Cairn derives the links between
  instances. Declared links come from people or from a file in the
  repository. Observed flows (RHACS network graph, tracing) are only
  suggestions, and a report shows the gaps between declared and observed.
- **A generic REST connector.** An administrator connects any internal
  source with a REST API by configuration only: URL, auth by secret name,
  paging, where the items and the key are, then the usual phase 4 mapping.
  No code in the configuration, an allowed hosts list, `GET` only. Most
  named connectors (SonarQube, Artifactory, RHACS) are presets of it.
  An OpenAPI spec can fill the form: base URL, auth kind, list calls,
  paging, item path, key and fields (section 6.1).
- **Roadmap.** A new phase 8, "Application delivery sources and API map".
  It needs phase 4 (engine, toolkit, OpenShift connector), the container
  pack of 3.5, and phase 5.1 for SBOM components. Section 7 gives the
  steps.

---

## 1. What exists today, and what this builds on

| What | Where | How this design uses it |
|---|---|---|
| Classes `application`, `application_instance` (one per environment), `business_service`, `software` | migration 0003 | `component` goes between `application` and `application_instance`. |
| Containers and images: container platform, namespace, container image, `uses_image`, identifier `image_digest` | 3.5, PR #64 (open) | The OpenShift and RHACS side of an application. |
| Identifiers per item, normalized, with uniqueness rules and a duplicates report | 3.3, migration 0022, ADR 0024 | New identifier kinds (section 3.2). Exact matches on them. Name likeness for weak hints. |
| Attributes on relationships | 3.4, migration 0023, ADR 0025 | Protocol, path, auth and criticality on `consumes` links. |
| Impact and dependencies graph | 2.5, migration 0021, ADR 0022 | The API map and the "what breaks if this API is down" view. No new graph code. |
| Sources, raw records, runs, identification rules, review queue, claims, push API, Python SDK | phase 4 design (`roadmap/design-phase4.md` in the project files) | Every delivery tool is a source. Manual links reuse the review queue decision. |
| Software components inside applications, SBOM upload, CVE matching | roadmap 5.1 to 5.3 | Xray gives the SBOM of each artifact version. |
| Tenancy: one owner organization per item, row level security | 2.7 to 2.9, ADR 0017 | Who may link what, and what a suggestion may show. |

---

## 2. The chain we want to see on an application page

The goal, for one application:

```text
business service
  └ application "Payments"                      (owner, criticality)
      └ component "payments-api"                (a Java back end)
          ├ Git repository   git.corp/pay/payments-api       [Git]
          ├ Sonar project    PAY_API                         [SonarQube]
          ├ package          com.corp.pay:payments-api       [Artifactory]
          │   └ version 2.4.1, sha256 ab12...                [Artifactory, Xray: 2 critical CVEs]
          └ instances
              ├ prod: workload pay-prod/payments-api on OpenShift DC1
              │   image sha256:9f3c...  = version 2.4.1      [OpenShift, RHACS: risk 7, 1 policy violation]
              └ preprod: JAR on host lnx-app-12, /opt/pay/payments-api.jar
                  sha256 ab12...  = version 2.4.1            [Tanium file or deploy record]
```

For the CVE scenario (vision.md), this chain answers: "this library is in
version 2.4.1 of payments-api (Xray), which runs in production on this
workload (OpenShift, RHACS), which serves the business service Payments
(criticality high)".

---

## 3. Data model

### 3.1 What becomes an item, and what stays a record

Rule: **an object becomes an item (CI) when its failure has impact, or
when it runs somewhere.** Otherwise it stays a raw record of its source,
linked to an item. This follows the existing principles: installed
software is not a CI, people are not CIs, history and impact are for
things that run.

| Object | Tool | Becomes | Why |
|---|---|---|---|
| Application | (people) | item `application` (exists) | Business view, owner, criticality. |
| Component | (people, or a file in the repository) | **new item class `component`** | The unit that is built and deployed. The anchor for build-time links. |
| Application instance per environment | (people, or derived) | item `application_instance` (exists) | Runs somewhere, has impact. |
| OpenShift workload (Deployment, StatefulSet, CronJob) | OpenShift connector (4.7), RHACS | item (workload class of the container pack) | Runs, has impact. RHACS is a second source on the same item. |
| Container image | OpenShift, RHACS, Artifactory | item `container_image` (3.5) | Shared by workloads, carries CVEs. |
| JAR deployed on a Linux host | Tanium file inventory, or a deploy record | item `application_instance` `runs_on` the host | Same as today for a non-container application. |
| Git repository | Git server | **record**, linked to a component | Does not fail at run time. Many of them. |
| Sonar project | SonarQube | **record**, linked to a component | A quality view of a repository. |
| Artifactory package (Maven coordinates, npm name, image name) | Artifactory | **record**, linked to a component | The list of versions is a build history, not an item. |
| Artifactory artifact version (one file, with its hash) | Artifactory, Xray | **record**; its SBOM goes to the `vuln` module (5.1) | Thousands of versions. Only the deployed ones matter, and they are reached by hash. |
| Xray scan results | Xray | `vuln` module (phase 5): components and findings per artifact version | CVE data, not CMDB data. |
| RHACS deployment, image, policy violations, risk score | RHACS | claims on the workload and image items; CVEs to the `vuln` module | Same objects as OpenShift, seen by a security tool. |

The other choice was "everything is an item": classes `git_repository`,
`sonar_project`, `artifact`. It is simpler to explain and reuses the item
screens. But it puts thousands of build-time objects in the impact graph,
in the item lists and in the duplicates report, with a lifecycle that
means nothing for them. We keep it as a fallback: the metamodel is data,
so an administrator can add a class later if the owner wants one (for
example a repository as an item, to give it an owner contact).

### 3.2 New metamodel data (inserts, no new principle)

- **Class `component`**, child of `ci`. Attributes: `kind` (lookup list:
  `backend`, `frontend`, `batch`, `library`, `other`), `language` (lookup
  list), `build_tool` (lookup list). Relationships:
  - `application` `contains` `component` (as for instances today).
  - `application_instance` `instance_of` `component` (new type, no
    impact; or reuse `contains` from the component side, to decide in
    the ADR).
  - workload `instance_of` `component` (an OpenShift workload is an
    instance too).
- **Class `api`**, child of `ci` (section 5).
- **New identifier kinds** (data in `cmdb.identifier_kind`):

  | Kind | Normalization | Example | Used to match |
  |---|---|---|---|
  | `git_url` | new mode `git_url`: lower-case host, no scheme, no user, no `.git`, `:` of SSH turned into `/` | `git.corp/pay/payments-api` | yes, global |
  | `maven_coordinates` | `exact` | `com.corp.pay:payments-api` | yes, global |
  | `npm_package` | `exact` | `@corp/pay-ui` | yes, global |
  | `image_repository` | `lower` | `registry.corp/pay/payments-api` (no tag) | yes, global |
  | `image_digest` | exists in 3.5 | `sha256:9f3c...` | yes, global |
  | `file_sha256` | `lower` | the hash of a JAR | yes, global |
  | `sonar_project_key` | `exact` | `PAY_API` | yes, global |
  | `k8s_workload` | `exact` | `dc1/pay-prod/Deployment/payments-api` | yes, global |

  A component holds the build-time keys (`git_url`, `maven_coordinates`,
  `sonar_project_key`, `image_repository`). An instance or a workload
  holds the run-time keys (`k8s_workload`, `image_digest`, `file_sha256`).
  The identification rules of phase 4 (section 1.5 of that design) get
  one more row per class. A uniqueness rule (3.3) on `git_url` for
  components stops two components from claiming the same repository by
  mistake (a mono-repository is the exception, see 3.4).

### 3.3 A link from a record to an item

Phase 4 already gives each raw record one sticky item (`source_record.ci_id`)
and a decision of a person (`decision`, `decided_by`). That covers most
cases: one Sonar project → one component.

We add one table for the cases phase 4 does not cover:

`recon.record_link` — a link between a raw record and an item, made by a
person or accepted from a suggestion.

| Column | Meaning |
|---|---|
| `record_id` → `recon.source_record`, `ci_id` → `cmdb.ci` | Primary key together. A record may link to several items (a mono-repository builds several components). |
| `role` | What the record is for the item: `source_code`, `quality`, `package`, `scan`, `runtime`. Data, from a lookup list. |
| `method` | `manual`, `suggestion`, `rule`, `chain` (found through an exact key, section 4.2). |
| `evidence` jsonb | For `suggestion` and `chain`: the keys that matched, to explain the link. |
| `linked_by`, `linked_at` | The actor and the time. |

`recon.link_refusal (record_id, ci_id, refused_by, refused_at)` keeps the
suggestions a person refused, so Cairn never proposes them again.

Rights and tenancy:

- To link or unlink, the caller needs the right to change the item
  (class right `update`, write scope of ADR 0017). Checked by a trigger,
  as for identifiers.
- A link is visible when its item is visible (row level security joins on
  the item).
- An unlinked record has no owner organization. It is visible to
  administrators and to callers with a grant on the default organization
  of its source. A product owner who searches "records to link" sees the
  records of the sources their organizations use, and only as
  suggestions for their own items (decided 2026-12-10).
- Each change of a link has a version in a history table, shown in the
  history of the item.

When a source sends a record that has a link, the engine refreshes the
shown data. When a record is gone (phase 4 policy for missing records),
the link stays but is marked "gone", so a person sees that a repository
was deleted or renamed.

### 3.4 Mono-repositories and shared things

- One repository builds several components: one record, several
  `record_link` rows. The uniqueness rule on `git_url` is then per
  `git_url` + path. Some repositories do build several components
  (owner, 2026-12-10), so the Git connector sends one record per folder
  that has a build file (`pom.xml`, `package.json`, `pyproject.toml`,
  `Dockerfile`), keyed by repository and path.
- One component is deployed by several applications (a shared library or
  a shared service): the component belongs to one application, and the
  others `depends_on` it, or `consumes` its API (section 5).
- A shared base image: it is an item (3.5); many images `built_from` it.
  It is not linked to an application.

### 3.5 One code base, several business units

The owner said (2026-12-10) that there are 500 to 1,000 repositories, and
that one code base can be deployed for several business units. With
tenancy (ADR 0017) this gives a clear split:

- The **component** (and its links to the repository, the Sonar project
  and the packages) belongs to the organization that builds it, usually
  the IT development organization. If that organization is marked
  `shared_read`, every business unit can read the component, its build
  data and its scan results, but only the builders change them.
- Each **instance** (an OpenShift workload or a JAR on a host) belongs to
  the business unit it runs for. The owner rules of phase 4 set it from a
  namespace label, a host, or the deploy record. A unit sees and changes
  only its own instances.
- The **application** can be one item per business unit (each unit has
  its own owner, criticality and business services) that all contain
  the same component, or one shared item. Recommended: one application
  per business unit when the units own and rate it on their own, because
  criticality and impact are per unit; the shared component carries the
  code.
- **CVE impact** then works per unit: a vulnerable library in the
  component reaches every instance, and each unit sees only its own
  instances and business services, while the IT department and the
  overseers see all of them.
- The **API map** follows the same split: an `api` item belongs to the
  builders; `consumes` links are between components, so they are shared;
  derived links between instances stay inside one unit and one
  environment, unless a person adds a cross-unit link by hand.

Volume: 500 to 1,000 repositories, with build folders perhaps 1,000 to
3,000 records per Git source. This is small for the engine of phase 4
(built for 100,000 records per run).

### 3.6 What data we show, and what we keep

Cairn is not a mirror of these tools. It keeps a small summary per record
(in the `payload` of the raw record), shows it, and gives a link to the
tool. History over time stays in the tool.

| Source | Summary kept | Becomes an attribute claim (filterable, from 6.1) |
|---|---|---|
| Git | URL, default branch, last commit date, archived flag | `archived` on the component |
| Artifactory | package, latest version, latest release date, the hash of each deployed version | none |
| Xray | per artifact version: counts of findings by severity, watch and policy violations | SBOM components and findings go to the `vuln` module (5.1, 5.3) |
| SonarQube | quality gate status, last analysis date, ratings (security, reliability), coverage | `quality_gate` on the component |
| OpenShift | workload, namespace, replicas, image digests, labels | the workload attributes of 4.7 |
| RHACS | risk score, number of policy violations, image CVE counts, exposure (route or node port) | `risk_score`, `exposed` on the workload |
| Linux JAR | host, path, file hash, service unit | the instance `runs_on` the host |

The "which source wins" rules of phase 4 apply when two sources give the
same field (OpenShift and RHACS both give the replicas of a workload).

---

## 4. How links are made

### 4.1 By hand: the "Sources" tab of a component and an application

A new tab on the item page, for `application`, `component`,
`application_instance` and workloads.

- One section per tool: Git, Artifactory, Xray, SonarQube, OpenShift,
  RHACS, Linux. Each linked record shows its summary (3.6), the date the
  source last saw it, how the link was made ("linked by Anna on 3 Dec",
  "found by image digest"), and a link to open it in the tool.
- On an application, the tab shows the sum of its components and
  instances, read only.
- **"Link a source"** opens a dialog:
  1. Pick the tool (the sources an administrator set up).
  2. A search box over the records of that tool, by name, key or URL.
     Records already linked to another item are marked, not hidden.
  3. **Suggestions first**, each with its reason and its strength
     (section 4.3).
  4. Pick one or more, pick the role if more than one fits, save.
- **"Not this one"** on a suggestion writes a refusal.
- **Unlink** removes a link (with history). A link found by a chain
  (4.2) cannot be removed alone: the person removes the anchor link, or
  marks the chain link "wrong", which writes a refusal.

A page **"Records to link"** per source lists the records with no link,
with their best suggestion, for bulk work: accept the suggestion, pick
another item, or "ignore this record" (a test repository, a sandbox
namespace). It uses the review queue of phase 4 and is filtered by the
caller's organizations.

The UI follows docs/ui-design.md: plain lists, no badges for normal
states. A strength is shown as text ("exact key", "similar name"), not a
colour scale.

### 4.2 Automatically: chains of exact keys

When a person links the anchor, Cairn follows exact keys to the rest.
These links get method `chain` and their evidence.

```text
component  --git_url-->            Git repository record
Git URL    --vcs.url in build-info--> Artifactory builds of this repository
           --sonar binding or sonar.links.scm--> Sonar project
Artifactory build --artifact sha256--> artifact version (record)
artifact version  --sha256 = image digest--> container image (item)
image digest      --running in--> OpenShift workload and RHACS deployment
artifact sha256   --same hash on a host--> JAR file found by Tanium, or a deploy record
image label org.opencontainers.image.source --> Git URL
```

Each arrow is one SQL join on a normalized identifier, run as a step of
the sync run, set based. This is the strongest answer to "names are not
the same": an image digest or a file hash is the same in Artifactory,
Xray, OpenShift and RHACS, whatever the names.

Which keys exist depends on the versions and the setup of the tools. To
check with the owner (section 9.2):

- Artifactory build-info has a `vcs` part (URL and revision) when builds
  are published with the JFrog CLI or the build plugins.
- SonarQube gives the repository of a project through its DevOps platform
  binding (`api/alm_settings/get_binding`), which some editions do not
  have. The project links (`api/project_links/search`, set by
  `sonar.links.scm`) are the fallback.
- Xray exports the components of an artifact as CycloneDX
  (`Export Component Details V2`). This feeds the SBOM upload of 5.1
  directly.
- The OCI label `org.opencontainers.image.source` is set only if the
  pipeline sets it.

### 4.3 Suggestions

When no chain exists, Cairn proposes links. Each suggestion has one or
more reasons. Strength, from strong to weak:

1. **Declared**: a label, a property or a file says the Cairn code of the
   component (see 4.4). It is the strongest suggestion, but a person still
   confirms it (owner, 2026-12-10).
2. **Exact key** shared with an item already linked: same Git URL, same
   Maven coordinates, same image repository.
3. **Same owner and close name**: the record's group, namespace or
   project is already linked to another component of the same
   application, and the names are alike.
4. **Name likeness** only: the `pg_trgm` likeness of 3.3, after removing
   common words (`-api`, `-service`, `-prod`, environment names). Never
   above "weak".

Suggestions are computed in SQL, as the caller, so row level security
hides items the caller may not read. A suggestion never names a hidden
item. They are computed after each run for new records, and on demand in
the dialog.

Cairn never links on a suggestion alone. A person accepts it, or an
administrator writes an explicit rule ("records of the Sonar source whose
key starts with `PAY_` go to the component with the same key without the
prefix"); a rule makes links with method `rule`.

### 4.4 The long-term fix: say the Cairn code at the source

Hand links do not scale to hundreds of repositories. The design
recommends a convention, so new applications link themselves:

- In each repository, a small file (for example `.cairn.yaml`) with the
  application and component codes, and the APIs the component provides
  and consumes (section 5.4).
- The pipeline copies the component code to: the OCI label
  `org.opencontainers.image.source` and a label such as
  `cairn.component`, the Kubernetes label `app.kubernetes.io/part-of` or
  `cairn.component`, a build property in Artifactory, a Sonar project
  tag, and the OpenTelemetry `service.name` (or a resource attribute
  such as `cairn.component`).
- Each connector reads these labels and sends them as identifiers. The
  match is then exact.

The owner agreed to the convention on 2026-12-10, with one rule: a
declared code makes a suggestion, and a person confirms the link in
Cairn. The "Records to link" page can confirm many declared links at
once. The file and label names are still a proposal. Hand links stay for
old applications.

### 4.5 Deployments of JARs on Linux

Two ways, both through the push API of phase 4 (5.1 of that design):

1. **A deploy record from the pipeline** (recommended): at each deploy,
   the pipeline posts one record: component code, environment, host,
   path, version, SHA-256. It is exact and cheap. The engine creates or
   updates the `application_instance` and its `runs_on` link.
2. **The file inventory of Tanium** (when its connector exists): JAR
   files with their path and hash on each host. Cairn matches the hash
   with Artifactory. This finds what was deployed by hand, which the
   pipeline does not see.

The same deploy record can be sent for OpenShift deploys. It gives the
environment, which a namespace name does not always say.

---

## 5. Mapping in-house APIs

### 5.1 The question

The in-house APIs call each other. We want to answer:

- Which components provide this API, and which consume it?
- If this API is down, which applications and business services are hit?
  (impact, 2.5)
- Who still uses version 1 of this API, before we remove it?
- Which calls happen that nobody declared?

### 5.2 Options

| Option | How | For | Against |
|---|---|---|---|
| A. Direct links | `application_instance depends_on application_instance`, with attributes (3.4) for the API name, path, protocol | Nothing new | The API is hidden in attributes. Version 1 users, "all consumers of this API" and API owners are hard to ask. |
| B. **API as an item** (recommended) | class `api`; component `provides` api; component `consumes` api | Clear map. The API has its own owner, version, spec and lifecycle. The impact walk goes through it. | One more item per API, and per environment links to derive (5.3). |
| C. API and endpoint per environment as items | `api` plus `api_endpoint` per environment | Precise | Many items, much to keep in step by hand. |

**Recommended: B.** It reuses everything (classes, links with attributes,
impact graph) and stays small.

### 5.3 Model

- **Class `api`**, child of `ci`. One item per contract and major
  version: `payments-api v1` and `payments-api v2` are two items, because
  consumers move from one to the other. Attributes:
  - `style`: lookup list `rest`, `soap`, `grpc`, `graphql`. The map
    holds HTTP APIs only (owner, 2026-12-10): Kafka topics and queues are
    out of scope for now. A list value can be added later without a
    change of model.
  - `version_major`, `spec_url` (URL type of 3.1), `base_path`,
    `visibility` (`internal`, `partner`, `public`), `status` through the
    item lifecycle (planned, active, deprecated as `maintenance` or a new
    state, retired).
  - Owner contact (2.3): usually the team of the provider.
  - Identifier kind `api_id`: the code used in the gateway or the spec.
- **Relationship types** (data, 3.1 and 3.4):
  - `provides`: component → api. Impact flows to the API (if the
    component fails, the API fails).
  - `consumes`: component → api. Impact flows to the consumer. Link
    attributes (3.4): `criticality` (`blocking`, `degraded`, `optional`),
    `protocol`, `auth` (lookup list: `mtls`, `oauth2`, `api_key`,
    `none`), `since_version` of the consumer, `notes`.
  - A `criticality` of `optional` on a `consumes` link stops the impact
    walk at that link. This needs a small change to the walk of 2.5
    (it reads an attribute of the link). To decide in the ADR; without it,
    every consumer is shown as hit.
- **Per environment.** The map above is logical (component level).
  For impact in production, Cairn **derives** links between instances: for
  each environment E, if component C consumes API X and component P
  provides X, then the instance of C in E `depends_on` the instance of P
  in E. A derived source (`api-map`) writes them through the phase 4
  engine, so they get claims and are removed when the logical map
  changes. An exception (the test environment of C calls production of
  P) is a link that a person adds by hand on the instances.

```text
component checkout-ui --consumes--> api payments-api v2 <--provides-- component payments-api
                                                                     │
instance checkout-ui prod  --depends_on (derived)-->  instance payments-api prod
```

### 5.4 Where the data comes from

People will not keep a map of hundreds of calls up to date by hand. The
design uses three kinds of sources, from most to least trusted:

1. **Declared in the repository** (recommended main source). The
   `.cairn.yaml` of 4.4 lists what the component provides (with the path
   of its OpenAPI file) and what it consumes (API code and major
   version). The Git connector reads it. As for components, a
   declaration is a suggestion that a person confirms (owner,
   2026-12-10); once confirmed, the link is a claim of the Git source,
   with the repository as evidence, and later changes of the file update
   it.
2. **Declared by hand** in Cairn: the item page of a component gets
   "Provides" and "Consumes" lists, and an API page lists its providers
   and consumers. Manual links win over the file (phase 4 lock), and the
   page says when they disagree.
3. **Observed, as suggestions only.** Observed flows are not intent: a
   health check or a test call is a flow, not a dependency. They feed a
   report, not the map:
   - The **RHACS network graph** shows the flows between deployments that
     RHACS saw. Cairn maps both ends to workloads, then to components.
   - **Tracing**: the applications send OpenTelemetry traces to
     **Elastic APM** (owner, 2026-12-10). The exit spans of a service
     name the service they call (`service.name` and
     `span.destination.service.resource`, or the target service of the
     span in recent versions; to check against the installed version).
     A small connector runs one aggregation query on the APM data in
     Elasticsearch per day (caller, callee, call count, last seen) and
     sends one record per pair. The Kibana service map is not used: its
     API is internal. The query is a `POST _search`, so this is a small
     coded connector, not the generic REST one (which is `GET` only).
     A service name is matched to a component like any other record:
     by the `service.name` that the convention of 4.4 sets, or by hand.
   There is no API gateway to read (owner, 2026-12-10).

A report **"API map gaps"** compares declared and observed:

- Observed, not declared: a call between two components that nobody
  declared. Action: declare it or explain it.
- Declared, never observed in 30 days: maybe a dead dependency.
- Consumers of a deprecated or retired API version.

### 5.5 Screens

- **API page**: the item page of class `api`, with tabs Providers,
  Consumers (with the link attributes), Versions (the other majors of the
  same API, by `api_id`), Impact (2.5).
- **API map**: the graph view of 2.5, filtered to the types `provides`
  and `consumes`, starting from an application, a component or an API.
  No new graph code. A full map of hundreds of APIs is not drawn; the
  graph stays bounded, as in ADR 0022.
- **Component page**: "Provides" and "Consumes" lists with add and
  remove, and the "Sources" tab of section 4.1.
- **Where an API runs** (added 2026-12-16): the API page lists the live
  instances of its providers (`instance_of`), with their environment and
  what they run on (`runs_on`). The application page lists the APIs that
  its components provide and consume, with the component. Read from the
  existing links, no new data.
- **Reports**: "API map gaps" and "Consumers of deprecated APIs", as
  saved filters once 6.1 and 6.3 exist.

---

## 6. Connectors

Each connector uses the toolkit of phase 4 (4.5): `collect()` gives
records, a mapping (data) says where fields go. All tools are on-prem, so
the no-cloud rule holds; this must be checked for each tool (section 9.2).

| Connector | Record types | Keys and identifiers sent | Notes |
|---|---|---|---|
| Azure DevOps Server (Git) | `repository`, `build_folder` (and the `.cairn.yaml` file) | `git_url`; component and API declarations | REST API with a read-only personal access token. Reads a few files per repository, not the code. |
| Azure DevOps Server (Pipelines) | `build` | build id, repository, commit, produced artifacts | Links a build to its repository without a name match. |
| Artifactory | `package`, `artifact_version`, `build` | `maven_coordinates`, `npm_package`, `image_repository`, `file_sha256`, `image_digest`, the VCS URL of the build | Only versions that are deployed, or the last N, to keep volume low. |
| Xray | `artifact_scan` | `file_sha256` or `image_digest` | SBOM as CycloneDX into 5.1. Counts as summary. |
| SonarQube | `project` | `sonar_project_key`, `git_url` from the binding or the links | Quality gate and ratings as summary. |
| OpenShift | as in 4.7 | `k8s_workload`, `image_digest`, labels | Already planned. Add the labels of 4.4. |
| RHACS | `deployment`, `image`, `network_flow` | `k8s_workload`, `image_digest` | Second source on the workloads and images. Network flows for 5.4. |
| Deploy records | `deployment` | component code, environment, host, `file_sha256` or `image_digest` | Push API, from a task of the Azure Pipelines release or deploy stage. |
| Tanium files | `file` | host, path, `file_sha256` | When the Tanium connector exists (after the roadmap). |

Dependencies: plain HTTPS with the standard library, as the phase 4
design does for OpenShift. No client library for these tools. Tests use a
small fake server with recorded answers.

### 6.1 A generic REST connector

The owner also wants to connect sources that have no connector of their
own: an in-house tool, a small inventory, another scanner. So Cairn gets
one **generic REST connector** (`rest`). An administrator sets it up as
data, on a screen, with no code.

**What a REST source says** (stored in `source_config` of phase 4, one
per source, with a version, like the mapping):

| Setting | Meaning |
|---|---|
| `base_url` | The root of the API. Its host must be in the allowed hosts list (see "Safety"). |
| `auth` | `none`, `basic`, `bearer`, `header` (a header name such as `X-Api-Key`) or `oauth2_client` (client credentials, with a token URL). Only the **name** of a secret; the value is in the worker's environment or a mounted file, as in phase 4. |
| `tls` | The internal CA bundle to trust, and an optional client certificate (by secret name). |
| `requests` | One or more record types. For each: a path (`/api/v2/projects`), fixed query parameters, and the record type it gives (`project`). |
| `pagination` | `none`, `page` (page and size parameters), `offset`, `cursor` (a field of the answer gives the next cursor), or `link` (the `Link` header). A maximum number of pages. |
| `items` | Where the list is in the answer, as a JSON Pointer (`/data/items`). |
| `key` | The field that is the record's stable key (`/id`). Required. |
| `incremental` | Optional: a query parameter that takes the time of the last good run (`updatedSince`). Then the run is not full, and the missing policy does not apply. |
| `details` | Optional: a second call per item (`/api/v2/projects/{id}`), with a limit per run. |
| `links` | Optional: fields that name another record or an identifier, for the links of phase 4 (2.6 of that design). |
| `rate` | Calls per second, timeout, number of retries on 429 and 5xx. |

The mapping of phase 4 then says where each field goes (class, name,
attributes, identifiers, owner organization), as for any source. The REST
connector only fetches records; it never decides anything.

**No code in the configuration.** Paths are JSON Pointers and a few fixed
templates (`{id}`, `{last_run_at}`). There is no script and no expression
language: a configuration that can run code is a hole in an on-prem tool.
When a source needs real logic, write a small connector with the SDK of
phase 4 (5.2 of that design) instead.

**Safety.** The worker calls from inside the network, so a bad
configuration could reach internal systems that Cairn should not touch.

- Only an administrator may create or change a REST source, and each
  change has a version in the history.
- An **allowed hosts list**, kept by an administrator (and in the Helm
  values of the deployment), names the hosts Cairn may call. A redirect to
  another host is refused.
- Only `GET` calls, plus `POST` to the token URL of `oauth2_client`.
- Limits: answer size (for example 50 MB), number of pages and calls per
  run, time per run. A run that goes over a limit fails and writes
  nothing, through the safety stop of phase 4.
- Secrets are never in the configuration, the raw records, the logs, the
  traces or the error messages. Headers are not logged.
- No call to a public cloud service: the allowed hosts are internal.

**Screens.**

- A form per REST source with the settings above, grouped: connection,
  requests, paging, mapping.
- **"Test"**: one call to the first page, as the worker would make it. It
  shows the status, the first items as Cairn reads them (key and mapped
  fields), and errors in plain words. Nothing is written.
- **"Dry run"**: a full run that stops after the plan of phase 4 (counts
  of create, update, link, review), as for the CSV import.
- The runs page of 4.8 shows REST runs like any other.

**Start from an OpenAPI spec.** Most internal APIs have an OpenAPI
(version 3.0 or 3.1) or Swagger 2 file. The administrator can give it, as
an upload or a URL on an allowed host, and Cairn fills the form from it.
The spec only helps to write the configuration: the saved configuration
is the same as one typed by hand, and a person checks it before it runs.

| From the spec | Fills |
|---|---|
| `servers` | `base_url` (the administrator picks one when there are several). |
| `securitySchemes` | `auth`: `http basic`, `http bearer`, `apiKey` in a header, `oauth2` client credentials with its token URL. Never a secret value. |
| `GET` operations that return a list | The choice of `requests`: Cairn lists them with their summary, and the administrator ticks the ones to read. Operations with a path parameter (`/projects/{id}`) are offered as `details` calls. |
| Query parameters named like `page`, `size`, `limit`, `offset`, `cursor`, `after`, `since`, `updatedSince` | A guess of `pagination` and `incremental`, shown as a guess. |
| The response schema (`$ref` resolved) | `items`: the first array of objects in the answer. `key`: a required field named `id`, `uuid` or `key`. The list of fields, so the mapping step offers them in a list instead of free text. |
| `x-` extensions and descriptions | Ignored. |

Rules:

- The spec is parsed in the API process. JSON works with the standard
  library. Cairn has no YAML reader at run time today (`pyproject.toml`
  has YAML only in the development tools), so a YAML spec needs a new
  dependency: PyYAML (MIT licence), approved by the owner on
  2026-12-10. It is recorded in `docs/dependencies.md` with a clean Trivy
  scan when 8.3 is built (ADR 0004).
  `$ref` is resolved only inside the same file. No external reference is
  fetched.
- A size limit on the spec (for example 5 MB) and on the depth of `$ref`.
- The spec is kept with the version of the configuration it filled, so a
  later spec can be compared: "the field `owner` is gone from the answer"
  is shown before a run fails on it.
- **Link to the API map.** When the spec describes one of our in-house
  APIs, it is the same file as the `spec_url` of an `api` item (section
  5.3). The form offers to record the source as a consumer of that API, so
  Cairn itself appears in the API map.

**Named connectors on top of it.** SonarQube, Artifactory, Xray and RHACS
all have REST APIs with simple paging. Where the generic connector is
enough, the "connector" of section 6 is only a **preset**: a configuration
and a mapping shipped with Cairn, which an administrator copies and fills
in. Code is written only where the generic connector cannot do it (the
`.cairn.yaml` file in Git, the chains by hash, the SBOM of Xray, the
network flows of RHACS). This keeps the code small and gives the generic
connector real use from day one.

**Out of scope for the generic connector:** writing back to a source,
webhooks that push into Cairn (the push API of phase 4 does that),
GraphQL, SOAP, and files on disk (the mapped CSV import and the JSON
bundle of 4.4 do that).

### 6.2 Testing the REST connector

Two kinds of tests, as the owner asked: a mocked API in CI, on every
change, and a manual test against a real public API.

**In CI: a fake API built from a spec.**

- A small fake server in the test code, written with the standard library
  (`http.server` in a thread, as the phase 4 design plans for OpenShift).
  No new tool in the check image: `ci/` is a protected path, and a Node
  mock server such as Prism would need the owner.
- The fake server loads **an OpenAPI spec and fixture answers** (JSON
  files in `tests/`). It serves the paths of the spec, and checks each
  fixture against the response schema of the spec, so a fixture can not
  drift from the spec. (Schema check: a small check of the types and
  required fields that the tests need, or the `jsonschema` library as a
  development dependency only, MIT licence, through ADR 0004.)
- It can act out each case the connector must handle:
  - each paging kind (`page`, `offset`, `cursor`, `link`), with an empty
    last page and a wrong `next`;
  - each auth kind, and a refused token (401, 403);
  - 429 with `Retry-After`, 500 then success, a timeout;
  - a redirect to a host that is not allowed (refused);
  - an answer over the size limit, too many pages (the run fails, nothing
    is written);
  - a field gone from the answer, a key missing or used twice;
  - a secret that must not show in logs, traces or errors (the test
    reads the captured logs).
- A copy of **one real public spec** (section below) is kept in `tests/`
  (its licence allows it, to check). A test fills the form from it, so
  "fill from a spec" is tested on a large real-world file, offline.
- An end-to-end UI test (ADR 0009) runs the form against the fake server:
  load the spec, tick a list call, "Test", "Dry run", save, run.
- CI never calls the internet. The tests start the fake server on
  `127.0.0.1`, which the test settings add to the allowed hosts.

**By hand: a real public API.**

A run against a real API shows what a fake server can miss (real paging,
real rate limits, a large spec). The owner offered to create an account.
Recommended source: **the NetBox public demo** (`demo.netbox.dev`).

| Why NetBox | |
|---|---|
| Close to our domain | It is an open-source inventory of devices, sites, racks, IP addresses and VMs. Its records map to Cairn classes (server, rack, subnet, virtual machine), so the test also checks a real mapping. |
| OpenAPI spec | Served by the instance at `/api/schema/` (OpenAPI 3, JSON or YAML). |
| Auth | A personal API token in the `Authorization` header (the exact form depends on the NetBox version), made after a free sign-up. |
| Paging | `limit` and `offset`, with a `next` URL in the answer. |
| Licence | Apache-2.0, so a copy of its spec can be kept in `tests/`. |

The owner chose the NetBox demo on 2026-12-10 and will create the
account. The other choice was **the GitHub REST API**, with a personal token. It tests
`Link` header paging, bearer auth and rate limits, and a very large spec
(published by GitHub in its `rest-api-description` repository). It is
also close to the Git connector of 8.4.

Rules for this test:

- It is **manual and outside production**: run from a development or
  sandbox install, by the owner or with the owner's token. It is not in
  CI, because CI must not depend on the internet or on a token.
- The public host is added to the allowed hosts of that install only.
  Production keeps internal hosts only (the on-prem rule).
- The token is given as a secret by name, as for any source, never in the
  repository or in a message.
- The steps and the expected result (counts per class, the "Test"
  answer) are written in a short test plan next to the end-to-end plan
  (`docs/e2e-ui-test-plan.md`), so anyone can run it again.
- Whether the demo still allows sign-up, and how long it keeps data, is
  to check when the test is written.

---

## 7. Where this fits in the roadmap

A new **phase 8, "Application delivery sources and API map"**, after the
current roadmap. The roadmap thread can add it to `docs/roadmap.md`; this
document does not change that file, to avoid conflicts.

It cannot start before:

- 4.1 to 4.5: sources, raw records, review queue, claims, push API, SDK.
- 4.7: the OpenShift connector (workloads, images).
- 3.5: the container pack (PR #64).
- 5.1 for the Xray SBOM part (8.6).

The owner decided on 2026-12-10: 8.1, 8.2 and 8.10 (components, hand
links and the API map) come **after phase 5 and before phases 6 and 7**.
The rest of phase 8 follows the current roadmap. The order of the items:

| Item | Content | Needs |
|---|---|---|
| 8.1 | Class `component`, identifier kinds of 3.2 (with the `git_url` normalization), `instance_of` links. Screens: components on the application page. | 3.3, 3.5 |
| 8.2 | `recon.record_link`, refusals, the "Sources" tab, the "Link a source" dialog, the "Records to link" page. | 4.1, 4.2, 8.1 |
| 8.3 | Generic REST connector (6.1): configuration screen, allowed hosts, "Test" and "Dry run", fill the form from an OpenAPI spec. Fake API from a spec in CI, and a manual test on the NetBox demo (6.2). | 4.5 |
| 8.4 | Git connector, `.cairn.yaml` reading (components only). | 4.5, 8.2 |
| 8.5 | Artifactory connector (a REST preset plus the chains by hash of 4.2), deploy records (4.5). | 8.3, 8.4, 4.7 |
| 8.6 | Xray connector, SBOM into the `vuln` module. | 8.5, 5.1 |
| 8.7 | SonarQube connector (a REST preset). | 8.3, 8.4 |
| 8.8 | RHACS connector (a REST preset for deployments, images, risk). | 4.7, 8.3, 8.5 |
| 8.9 | Suggestions (4.3) and rules for links. | 8.2 and at least two connectors |
| 8.10 | Class `api`, `provides` and `consumes` with attributes, API page, API map view, manual declarations. | 2.5, 3.4, 8.1 |
| 8.11 | API declarations from `.cairn.yaml`, derived instance links per environment. | 8.4, 8.10 |
| 8.12 | Observed flows (RHACS network graph, then Elastic APM), "API map gaps" report. | 8.8, 8.11 |

8.1, 8.2 and 8.10 work with hand links only, before any connector. They
are a good first step if the owner wants value early: product owners can
declare their components and APIs by hand, and the impact graph uses them
at once.

Each item gets its ADR when it starts, as the roadmap asks. The first
ADRs needed: the `component` class and `instance_of` (8.1), record links
and their tenancy (8.2), the generic REST connector and its allowed hosts
(8.3), the `api` class and the optional-consumer rule in the impact walk
(8.10).

---

## 8. Risks

| Risk | Answer |
|---|---|
| A wrong suggestion links a repository to the wrong application, and CVE answers become wrong. | Links only by a person or an explicit rule. Evidence kept on each link. Chain links show their anchor. |
| Hand links rot when tools rename things. | Links are on the record's stable key (repository id, project key), not its name. A record that is gone is shown as gone. The convention of 4.4 fixes new applications at the source. |
| Too much data: thousands of artifact versions and scans. | Only deployed versions and the last N are kept. Raw records keep the latest state, not each run. |
| Observed flows create a false map. | Observed flows are never links, only a report. |
| Read leak through suggestions or unlinked records. | Suggestions computed as the caller. Unlinked records follow the visibility rule decided in section 9.1. Leak tests for every new GET, as in phase 4. |
| An API map of hundreds of APIs is unreadable. | Start from one item, bounded graph (ADR 0022). Lists and reports for the full view. |
| A REST source is set up to call an internal system it should not reach, or leaks a secret. | Admin only, allowed hosts list, `GET` only, no redirects to other hosts, secrets by name only and never logged, limits per run. |
| The tools are not set up the way the chains need (no build-info, no Sonar binding). | Chains are optional: each one adds links when its key exists. Hand links always work. |

---

## 9. Decisions and open questions

### 9.1 Decided with the owner (2026-12-10)

| Question | Answer |
|---|---|
| Git server and CI/CD tool | Azure DevOps Server, for Git and for pipelines. |
| A `.cairn.yaml` file and pipeline labels | Yes, but a declared code only makes a suggestion; a person confirms the link. The same holds for API declarations. |
| Who sees records that are not linked | Administrators and people with a grant on the default organization of the source. Product owners see them only as suggestions for their own items. |
| Name of the level between application and instance | `component`. |
| Mono-repositories | Some exist: one record per build folder. |
| Tool versions | Close to the latest versions of each tool. Each connector targets the current API and is checked against the installed version when it is built. |
| Hosting | All the tools are on-prem. |
| SonarQube | Community edition, with a plugin that links projects to repositories for pull requests. The link of a project to its repository (4.2) is read from that binding where the plugin exposes it, with the project links as fallback; to check against the plugin when 8.7 is built. |
| API volume | About 3,000 API instances (the same APIs deployed in several environments and business units). The `api` items stay per contract and major version, so they are far fewer; the instance links are derived (5.3). The map is always drawn from one item, bounded as in ADR 0022. |
| Size | 500 to 1,000 repositories. One code base can be deployed for several business units (section 3.5). |
| Observed API calls | RHACS network graph, and OpenTelemetry traces in Elastic APM. No API gateway. |
| Event topics and queues in the API map | No, HTTP APIs only for now. |
| Priority | 8.1, 8.2 and 8.10 after phase 5, before phases 6 and 7. |
| REST connector auth and paging | All kinds from the start: basic, bearer, header key, OAuth2 client credentials; page, offset, cursor and `Link` paging. |
| YAML specs | Add PyYAML (MIT) at run time. |
| Public source for the manual REST test | The NetBox public demo; the owner creates the account. |

### 9.2 Still open

Nothing for now. New questions go here when an item of phase 8 starts.

## Sources checked

- JFrog Xray, Export Component Details V2 (CycloneDX):
  <https://jfrog.com/help/r/xray-rest-apis/export-component-details-v2>
- RHACS network graph (observed flows between deployments):
  <https://docs.redhat.com/en/documentation/red_hat_advanced_cluster_security_for_kubernetes/4.11/html/operating/manage-network-policies>
- SonarQube project binding to a repository:
  <https://docs.sonarsource.com/sonarqube-community-build/project-administration/maintaining-project/changing-project-binding>
- NetBox REST API and its OpenAPI schema:
  <https://netboxlabs.com/docs/netbox/v4.5/integrations/rest-api>
- GitHub OpenAPI description of its REST API:
  <https://docs.github.com/en/rest/about-the-rest-api/about-the-openapi-description-for-the-rest-api>
